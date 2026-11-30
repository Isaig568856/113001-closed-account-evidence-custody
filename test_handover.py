"""按需求逐条核对退会账号的资料托管与限案归还。"""
import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from handover import Denied, Rejected, Service, load
from handover import state

HERE = Path(__file__).parent
RECORDS = HERE / 'records'


def service():
    return Service.from_directory(RECORDS)


def paused(outcome):
    return {pause.item: pause.reason for pause in outcome.paused}


def renewed(s, at, items=None):
    """本人续办并由协会复核，得到可直接办理的申请。"""
    renewal = s.renew_personal('personal-1', at, items=items)
    return s.review(renewal.id, 'contact-new', at, items=items)


class AccountTests(unittest.TestCase):
    def test_closed_account_cannot_be_company_requester_at_release(self):
        # s3 的用工在 40 结束；45 以后账号已不能操作 farm-x 的资料。
        with self.assertRaises(Denied):
            service().dispatch('company-1', 45, 'reviewer', 'contact-new')

    def test_company_request_may_be_lodged_while_account_open(self):
        # 用工在 40 结束；39 分钟时 s3 仍可操作并领取原单位的资料。
        s = service()
        outcome = s.dispatch('company-1', 39, 'reviewer', 'former-staff')
        self.assertEqual(outcome.released, ['pay-r1', 'pay-r2'])

    def test_successor_must_restate_share_request(self):
        s = service()
        restated = s.restate_company('company-1', 'contact-new', 50)
        self.assertEqual(restated.restates, 'company-1')
        outcome = s.dispatch(restated.id, 50, 'reviewer', 'contact-new')
        self.assertEqual(outcome.released, ['pay-r2'])

    def test_successor_only_after_their_start(self):
        with self.assertRaises(Denied):
            service().restate_company('company-1', 'contact-new', 39)

    def test_non_successor_cannot_restate(self):
        with self.assertRaises(Denied):
            service().restate_company('company-1', 'reviewer', 50)


class PersonalRenewalTests(unittest.TestCase):
    def test_stale_original_confirmation_needs_new_verification(self):
        # 原申请在 36 确认、依据 70 到期；71 已经没有可核对的本人核验。
        with self.assertRaises(Denied):
            service().dispatch('personal-1', 71, 'reviewer', 'subject-w')

    def test_renewal_requires_current_verification(self):
        with self.assertRaises(Denied):
            service().renew_personal('personal-1', 71)

    def test_renewal_keeps_original_items(self):
        s = service()
        renewal = s.renew_personal('personal-1', 50)
        self.assertEqual(renewal.renewal_of, 'personal-1')
        self.assertEqual(renewal.items, ['pay-r1', 'pay-r2', 'shift-t'])
        self.assertEqual(renewal.evidence, 'subject-w')

    def test_renewal_cannot_exceed_original(self):
        s = service()
        s.renew_personal('personal-1', 50)
        with self.assertRaises(Rejected):
            s.renew_personal('personal-1', 50, request_id='again')

    def test_confirmed_personal_request_needs_verification_at_pickup(self):
        s = service()
        outcome = s.dispatch('personal-1', 50, 'reviewer', 'subject-w')
        self.assertEqual(outcome.released, ['pay-r2'])

    def test_renewal_must_happen_before_verification_lapses(self):
        s = service()
        renewal = s.renew_personal('personal-1', 69)
        with self.assertRaises(Denied):
            s.dispatch(renewal.id, 71, 'reviewer', 'subject-w')

    def test_company_request_cannot_be_renewed_personally(self):
        with self.assertRaises(Rejected):
            service().renew_personal('company-1', 50)


class HoldTests(unittest.TestCase):
    def test_hold_pauses_only_its_part(self):
        s = service()
        renewed(s, 50)
        outcome = s.dispatch('personal-r1', 50, 'reviewer', 'subject-w')
        self.assertEqual(paused(outcome), {
            'pay-r1': 'hold', 'shift-t': 'already-released'})
        self.assertEqual(outcome.released, ['pay-r2'])

    def test_hold_arriving_during_dispatch_pauses(self):
        s = service()
        renewed(s, 50)
        outcome = s.dispatch('personal-r1', 50, 'reviewer', 'subject-w',
                             started_at=42)
        self.assertEqual(paused(outcome)['pay-r1'], 'hold')

    def test_hold_released_before_dispatch_no_longer_pauses(self):
        s = service()
        s.release_hold('hold-r1', 61)
        # 62 时本人核验已过期（70 前办理），先按有效期内的 62 续办并由协会复核；
        # pay-r1 已在 60 到保管期，解除保全后退出可发状态，不因续办而重开。
        renewal = s.renew_personal('personal-1', 62)
        s.review(renewal.id, 'contact-new', 62)
        outcome = s.dispatch(renewal.id, 62, 'reviewer', 'subject-w')
        self.assertEqual(paused(outcome)['shift-t'], 'already-released')
        self.assertEqual(paused(outcome)['pay-r1'], 'retention-expired')
        self.assertEqual(outcome.released, ['pay-r2'])

    def test_already_released_part_cannot_be_reissued(self):
        s = service()
        renewed(s, 50)
        s.dispatch('personal-r1', 50, 'reviewer', 'subject-w')
        outcome = s.dispatch('personal-r1', 55, 'reviewer', 'subject-w')
        self.assertEqual(paused(outcome)['pay-r2'], 'already-released')
        self.assertEqual(outcome.released, [])


class RetentionTests(unittest.TestCase):
    def test_expired_unsent_material_leaves_dispatchable_state(self):
        s = service()
        renewed(s, 50)
        outcome = s.dispatch('personal-r1', 65, 'reviewer', 'subject-w')
        self.assertEqual(paused(outcome)['pay-r1'], 'retention-expired')
        self.assertEqual(paused(outcome)['shift-t'], 'already-released')

    def test_hold_blocks_retention_disposal_while_active(self):
        s = service()
        # 把已解除的保全恢复为仍在保全中，模拟保管期内先到的一次保全。
        s.ledger.holds[0].released_at = None
        s.archive_expired(70)
        self.assertNotIn('pay-r1', s.archived)
        # 同一次核对里，不属于争议的 pay-r2 照常按保管期处置。
        self.assertEqual(s.archived['pay-r2'], 63)

    def test_release_of_expired_material_closes_it(self):
        s = service()
        s.release_hold('hold-r1', 61)
        self.assertEqual(s.archived['pay-r1'], 61)

    def test_disposition_query_after_expiry(self):
        s = service()
        s.release_hold('hold-r1', 61)
        fact = s.identity_and_disposition('reviewer', 'pay-r1', at=70)
        self.assertEqual(fact['archived_at'], 61)
        self.assertEqual(fact['holds'][0]['released_at'], 61)
        self.assertEqual(fact['owner'], 's3')

    def test_only_custodian_can_query_disposition(self):
        with self.assertRaises(Denied):
            service().identity_and_disposition('contact-new', 'pay-r1')


class ReviewTests(unittest.TestCase):
    def test_association_review_and_custody_are_separate(self):
        with self.assertRaises(Denied):
            service().review('personal-1', 'reviewer', 50)

    def test_approval_narrows_the_released_scope(self):
        s = service()
        renewal = s.renew_personal('personal-1', 50)
        s.review(renewal.id, 'contact-new', 50, items=['pay-r2'])
        outcome = s.dispatch(renewal.id, 50, 'reviewer', 'subject-w')
        self.assertEqual(outcome.released, ['pay-r2'])
        self.assertEqual(paused(outcome)['pay-r1'], 'out-of-scope')

    def test_approval_cannot_exceed_request(self):
        s = service()
        renewal = s.renew_personal('personal-1', 50, items=['pay-r2'])
        with self.assertRaises(Rejected):
            s.review(renewal.id, 'contact-new', 50, items=['pay-r1'])


class QueryTests(unittest.TestCase):
    def test_actual_release_range_visible_to_subject(self):
        s = service()
        renewed(s, 50)
        s.dispatch('personal-r1', 50, 'reviewer', 'subject-w')
        rows = s.released_to('subject-w')
        self.assertEqual([row['items'] for row in rows],
                         [['shift-t'], ['pay-r2']])

    def test_successor_cannot_read_personal_range(self):
        with self.assertRaises(Denied):
            service().released_to('contact-new')


class StateTests(unittest.TestCase):
    def test_round_trip_dispatch(self):
        s = service()
        renewed(s, 50)
        s.dispatch('personal-r1', 50, 'reviewer', 'subject-w')
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'state.json'
            state.save(s, path)
            again = service()
            state.apply(again, path)
        self.assertEqual(again.released_to('subject-w'), s.released_to('subject-w'))
        outcome = again.dispatch('personal-r1', 55, 'reviewer', 'subject-w')
        self.assertEqual(paused(outcome)['pay-r2'], 'already-released')


if __name__ == '__main__':
    unittest.main()
