"""退会账号的资料托管、限案归还与安全经办。

一次办理只用业务时钟的相对分钟。所有区间都按“结束时刻不计入”理解：
工作的结束、核验的结束、保管期的结束、保全的解除时刻都不算在有效时段内。
"""
from dataclasses import dataclass, field
from pathlib import Path

from .model import Hold, Receipt, Request, load


class Denied(Exception):
    """身份、账号或授权不满足办理条件。"""


class Rejected(Exception):
    """申请或操作本身不成立。"""


# 暂停原因
ALREADY_RELEASED = 'already-released'
RETENTION_EXPIRED = 'retention-expired'
ON_HOLD = 'hold'
VERSION_CHANGED = 'version-changed'
OUT_OF_SCOPE = 'out-of-scope'


@dataclass
class Pause:
    item: str
    reason: str
    detail: str


@dataclass
class Outcome:
    receipt: Receipt | None
    released: list[str] = field(default_factory=list)
    paused: list[Pause] = field(default_factory=list)

    @property
    def complete(self):
        return bool(self.released) and not self.paused


class Service:
    """在已载入的资料上办理派发、续办、重申、保全解除和期满处置。"""

    def __init__(self, ledger):
        self.ledger = ledger
        self.archived = {}          # 记录号 -> 退出可发状态的分钟
        self.receipts = list(ledger.receipts)
        self._released = {}         # 记录号 -> 回执号
        self._receipt_seq = 0
        for hold in self.ledger.holds:
            if hold.archived_at is not None:
                self.archived.setdefault(hold.record, hold.archived_at)
        for receipt in self.receipts:
            self._index_receipt(receipt)
        self._snapshot_versions()

    @classmethod
    def from_directory(cls, directory):
        return cls(load(Path(directory)))

    # 载入后的整理 ---------------------------------------------------------

    def _index_receipt(self, receipt):
        for item in receipt.items:
            self._released.setdefault(item, receipt.id)
            if item not in receipt.versions and item in self.ledger.records:
                receipt.versions[item] = self.ledger.records[item].version

    def _snapshot_versions(self):
        """获批版本以申请确认时的记录版本为准；旧资料没有版本字段时在此补齐。"""
        for request in self.ledger.requests.values():
            for item in request.items:
                if item not in request.versions and item in self.ledger.records:
                    request.versions[item] = self.ledger.records[item].version
        for receipt in self.receipts:
            self._index_receipt(receipt)

    # 查对象 ---------------------------------------------------------------

    def _actor(self, actor_id):
        try:
            return self.ledger.actors[actor_id]
        except KeyError:
            raise Rejected(f'没有人员 {actor_id}') from None

    def _record(self, record_id):
        try:
            return self.ledger.records[record_id]
        except KeyError:
            raise Rejected(f'没有材料 {record_id}') from None

    def _request(self, request_id):
        try:
            return self.ledger.requests[request_id]
        except KeyError:
            raise Rejected(f'没有申请 {request_id}') from None

    def _proof_for(self, person, minute):
        for actor in self.ledger.actors.values():
            if actor.person == person and actor.proof and actor.proof_valid_at(minute):
                return actor
        return None

    def _holds_for(self, record_id):
        return [hold for hold in self.ledger.holds if hold.record == record_id]

    def _active_holds(self, record_id, minute):
        return [hold for hold in self._holds_for(record_id) if hold.active_at(minute)]

    def _record_version_at(self, record_id, minute):
        """记录在某一分钟时的版本。资料只保留当前版本，因此当前版本视为全程有效。"""
        return self.ledger.records[record_id].version

    def _covers(self, hold, record_id, version):
        """保全版本缺省时，按保全生效时该记录的版本理解。

        资料只保留当前版本，无法还原历史版本，所以缺省一律对应当前版本。
        """
        bound = hold.version if hold.version is not None else \
            self._record_version_at(record_id, hold.active_from)
        return bound == version

    # 保管期与保全 ---------------------------------------------------------

    def archive_expired(self, at):
        """让超过保管期且此刻未保全的材料退出可发状态，并留下处置事实。

        解除保全时才知道已过期的材料，处置事实记在保全记录上；
        其余材料按保管期届满分钟记入处置台账。
        """
        newly = []
        for record in self.ledger.records.values():
            if record.id in self.archived or at < record.retention_end:
                continue
            # 只有针对当前版本的争议保全才冻结保管期；其他版本不属于争议。
            frozen = [hold for hold in self._active_holds(record.id, at)
                      if self._covers(hold, record.id, record.version)]
            if frozen:
                continue  # 争议保全中的材料在解除后另行处理
            ending = [hold for hold in self._holds_for(record.id)
                      if hold.released_at is not None
                      and self._covers(hold, record.id, record.version)
                      and record.retention_end <= hold.released_at <= at]
            ended = [hold.released_at for hold in self._holds_for(record.id)
                     if hold.released_at is not None
                     and self._covers(hold, record.id, record.version)]
            archived_at = max([record.retention_end, *ended])
            self.archived[record.id] = archived_at
            for hold in ending:
                hold.archived_at = archived_at
            newly.append(record.id)
        return newly

    def release_hold(self, hold_id, at=None):
        """解除保全。

        解除时刻不计入保全时段。解除后只对仍可合法领取的部分再开放办理：
        保管期已过的材料随即退出可发状态，不再开放领取。
        """
        matches = [hold for hold in self.ledger.holds if hold.id == hold_id]
        if not matches:
            raise Rejected(f'没有保全 {hold_id}')
        hold = matches[0]
        minute = hold.released_at if at is None else at
        if minute is None:
            raise Rejected('解除保全需要时间')
        if minute < hold.active_from:
            raise Rejected('解除时间早于保全生效时间')
        if hold.released_at is not None and hold.released_at != minute:
            raise Rejected('该保全已经解除，不能改写解除时间')
        if hold.released_at is None:
            hold.released_at = minute
        # 解除时保管期已过的材料就此退出可发状态，不能继续领取。
        self.archive_expired(minute)
        return hold

    def add_hold(self, record_id, reason, active_from, hold_id=None, version=None):
        """登记新的争议保全；只暂停该记录（默认当前位置的那一版）的归还。"""
        record = self._record(record_id)
        if active_from < 0:
            raise Rejected('保全生效时间不能为负')
        used = {hold.id for hold in self.ledger.holds}
        name = hold_id or f'hold-{record.id}-{len(used) + 1}'
        if name in used:
            raise Rejected(f'保全编号 {name} 已存在')
        hold = Hold(id=name, record=record.id, reason=reason,
                    active_from=active_from, version=version)
        self.ledger.holds.append(hold)
        return hold

    # 本人续办与单位重申 ---------------------------------------------------

    def renew_personal(self, original_id, at, request_id=None, items=None):
        """此前确认属于本人的副本申请，由本人重新核验后续办。

        原确认所用的核验依据已过期也不要紧，续办本身就是重新核验；
        但本人在此刻必须有一份处于有效期的核验，且原确认必须在过去。
        """
        original = self._request(original_id)
        if original.kind != 'personal':
            raise Rejected('只有本人的副本申请可以续办')
        if original.confirmed_at is None:
            raise Rejected('原申请尚未确认')
        if at < original.confirmed_at:
            raise Rejected('续办时间早于原申请确认时间')
        if getattr(original, 'renewed_by', None):
            raise Rejected('该申请已经续办过，不能重复续办')
        proof = self._proof_for(original.person, at)
        if proof is None:
            raise Denied('此刻没有处于有效期的本人核验，不能续办')
        chosen = self._choose_items(original, items, owner=original.person)
        renewal = Request(
            id=request_id or self._next_request_id('personal'),
            kind='personal',
            person=original.person,
            organization=None,
            by=original.person,
            items=chosen,
            requested_at=at,
            # 续办只完成本人的重新核验；归还日前仍由协会复核身份与范围。
            confirmed_at=None,
            renewal_of=original.id,
            evidence=proof.id,
        )
        self._register_request(renewal)
        original.renewed_by = renewal.id
        return renewal

    def restate_company(self, original_id, by_actor_id, at, request_id=None, items=None):
        """原单位的共享申请只留给正式接替的联系人重新提出。"""
        original = self._request(original_id)
        if original.kind != 'company':
            raise Rejected('只有单位的共享申请可以重申')
        if at < original.requested_at:
            raise Rejected('重申时间早于原申请')
        actor = self._actor(by_actor_id)
        self._require_contact(actor, original.organization, at,
                              '接替联系人未在有效任职内，不能重申单位申请')
        chosen = self._choose_items(original, items, member=original.organization)
        restated = Request(
            id=request_id or self._next_request_id('company'),
            kind='company',
            person=None,
            organization=original.organization,
            by=actor.id,
            items=chosen,
            requested_at=at,
            restates=original.id,
        )
        self._register_request(restated)
        return restated

    def _choose_items(self, original, items, owner=None, member=None):
        chosen = list(original.items) if items is None else list(items)
        if not chosen:
            raise Rejected('至少要保留一项材料')
        if len(set(chosen)) != len(chosen):
            raise Rejected('材料不能重复')
        for item in chosen:
            if item not in original.items:
                raise Rejected(f'{item} 不在原申请范围内')
            record = self._record(item)
            if owner is not None and record.owner != owner:
                raise Rejected(f'{item} 不属于本人')
            if member is not None and record.member != member:
                raise Rejected(f'{item} 不属于该单位')
        return chosen

    def _register_request(self, request):
        if request.id in self.ledger.requests:
            raise Rejected(f'申请编号 {request.id} 已存在')
        for item in request.items:
            self._record(item)
            request.versions[item] = self.ledger.records[item].version
        if request.approved_items is not None:
            for item in request.approved_items:
                if item not in request.items:
                    raise Rejected(f'{item} 不在申请范围内')
                self._record(item)
        self.ledger.requests[request.id] = request

    def _next_request_id(self, kind):
        index = 1
        while f'{kind}-r{index}' in self.ledger.requests:
            index += 1
        return f'{kind}-r{index}'

    def review(self, request_id, confirmed_by, at, items=None):
        """协会复核身份与材料范围，批准本次可办理的项。

        复核人和领取时的受托复核人是不同角色；未批准的项不出现在批准范围里。
        """
        request = self._request(request_id)
        reviewer = self._actor(confirmed_by)
        if reviewer.role == 'custodian':
            raise Denied('协会复核不应由受托保管方兼任')
        if at < request.requested_at:
            raise Rejected('复核时间早于申请')
        if request.confirmed_at is not None and request.confirmed_at != at:
            raise Rejected('该申请已经复核')
        approved = request.items if items is None else list(items)
        if not approved:
            raise Rejected('批准范围不能为空')
        if len(set(approved)) != len(approved):
            raise Rejected('批准范围含重复材料')
        if request.kind == 'personal' and self._proof_for(request.person, at) is None:
            raise Denied('复核身份时没有处于有效期的本人核验')
        if request.kind == 'company':
            by = self._request_authority(request)
            if not by.work_valid_at(at):
                raise Denied('复核时提出人账号已不能操作原单位的资料')
        for item in approved:
            if item not in request.items:
                raise Rejected(f'{item} 不在申请范围内')
            record = self._record(item)
            if request.kind == 'personal' and record.owner != request.person:
                raise Rejected(f'{item} 不属于本人')
            if request.kind == 'company' and record.member != request.organization:
                raise Rejected(f'{item} 不属于该单位')
        request.confirmed_at = at
        request.confirmed_by = reviewer.id
        request.approved_items = list(approved)
        return request

    # 派发 -----------------------------------------------------------------

    def dispatch(self, request_id, at, custodian_id, recipient_id,
                 started_at=None):
        """受托方在领取时核对领取人、获批版本和逐项已核实状态后派发。

        started_at 早于 at 时表示派发正在办理；保全或期满只要在发出前生效，
        对应部分就暂停，其余材料照常发出。
        """
        request = self._request(request_id)
        custodian = self._actor(custodian_id)
        recipient = self._actor(recipient_id)
        if custodian.role != 'custodian':
            raise Denied('派发应由受托保管方复核')
        if started_at is None:
            started_at = at
        if started_at > at:
            raise Rejected('派发开始时间不能晚于发出时间')
        if at < request.requested_at:
            raise Rejected('发出时间早于申请时间')
        self._check_operable(request, at)
        self._check_recipient(request, recipient, at)
        self.archive_expired(at)

        # 一次派发可未全部发出：只把此刻仍可领取的部分写成回执。
        # 保全若在办理开始后、发出前先到，对应部分暂停；其余材料照常发出。
        outcome = Outcome(receipt=None)
        released = []
        for item in request.items:
            if item not in request.scope:
                outcome.paused.append(Pause(item, OUT_OF_SCOPE, '协会未批准该项'))
                continue
            reason = self._pause_reason(request, item, at, started_at)
            if reason is not None:
                outcome.paused.append(reason)
            else:
                released.append(item)

        if released:
            receipt = Receipt(
                id=self._next_receipt_id(),
                request=request.id,
                items=released,
                released_at=at,
                custodian=custodian.id,
                recipient=recipient.id,
                versions={item: request.versions[item] for item in released},
            )
            self.receipts.append(receipt)
            for item in released:
                self._released.setdefault(item, receipt.id)
            outcome.receipt = receipt
            outcome.released = released
        return outcome

    def _check_operable(self, request, at):
        if request.kind == 'personal':
            if request.confirmed_at is None:
                raise Denied('本人申请尚未确认')
            if request.confirmed_at > at:
                raise Denied('本人申请尚未到确认时间')
            if self._proof_for(request.person, at) is None:
                raise Denied('领取时没有处于有效期的本人核验，需本人重新核验续办')
            return
        by = self._request_authority(request)
        # 申请提出时账号必须仍可操作原单位的资料。
        if not by.work_valid_at(request.requested_at):
            raise Denied('提出申请时账号已不能操作原单位的资料')
        # 办理领取时原申请人账号若已关闭，共享申请只能由接替联系人重申。
        if not by.contact_valid_at(at):
            raise Denied('原申请人账号已关闭，共享申请需由接替联系人重申')

    def _request_authority(self, request):
        """核对单位申请的提出人。

        申请里的 by 是人员代号，人员表可能只留下其任职或账号记录。
        先按人员代号找同一单位且提出时仍在任的记录；找不到时，只有该单位
        在提出时恰好一名联系人才可确定提出人，否则视为无法核对。
        """
        actor = self.ledger.actors.get(request.by)
        if actor is not None and actor.member == request.organization:
            return actor
        candidates = [candidate for candidate in self.ledger.actors.values()
                      if candidate.person == request.by
                      and candidate.member == request.organization
                      and not candidate.proof]
        if len(candidates) == 1:
            return candidates[0]
        at_request = [candidate for candidate in self.ledger.actors.values()
                      if candidate.member == request.organization
                      and not candidate.proof
                      and candidate.contact_valid_at(request.requested_at)]
        if len(at_request) == 1:
            return at_request[0]
        raise Rejected(f'无法核对申请 {request.id} 的提出人')

    def _check_recipient(self, request, recipient, at):
        if request.kind == 'personal':
            if recipient.person != request.person or not recipient.proof:
                raise Denied('领取人不是本人核验身份')
            if not recipient.proof_valid_at(at):
                raise Denied('领取时本人核验已不在有效期，需重新核验')
            return
        self._require_contact(recipient, request.organization, at,
                              '领取人不是该单位在任联系人')

    @staticmethod
    def _require_contact(actor, organization, at, message):
        if actor.member != organization or not actor.contact_valid_at(at):
            raise Denied(message)

    def _pause_reason(self, request, item, at, started_at=None):
        record = self._record(item)
        if item in self._released:
            return Pause(item, ALREADY_RELEASED, self._released[item])
        if item in self.archived:
            return Pause(item, RETENTION_EXPIRED, str(self.archived[item]))
        if started_at is None:
            started_at = at
        approved = request.versions.get(item)
        holds = [hold for hold in self._holds_for(item) if hold.blocks(started_at, at)]
        # 保全只暂停它保留的那一版；保全未写版本时按当前版本理解。
        disputed = [hold for hold in holds
                    if approved is None or self._covers(hold, item, approved)]
        if disputed:
            return Pause(item, ON_HOLD, disputed[0].id)
        # 未保全的版本被替换后，原获批版本已不存在，不能拿别的版本充数。
        if approved is not None and approved != record.version:
            return Pause(item, VERSION_CHANGED, f'获批 {approved}，现存 {record.version}')
        return None

    def _next_receipt_id(self):
        self._receipt_seq += 1
        used = {receipt.id for receipt in self.receipts}
        while f'receipt-{self._receipt_seq}' in used:
            self._receipt_seq += 1
        return f'receipt-{self._receipt_seq}'

    # 查询 -----------------------------------------------------------------

    def released_to(self, actor_id):
        """本人查询实际发出的副本范围。

        回执可能没有记录领取人（历史资料）；只要来自本人的申请，也算发给本人。
        """
        actor = self._actor(actor_id)
        if not actor.person or not actor.proof:
            raise Denied('只有本人核验身份可以查询自己的副本')
        mine = []
        for receipt in self.receipts:
            request = self.ledger.requests.get(receipt.request)
            if request is None or request.kind != 'personal':
                continue
            if request.person != actor.person:
                continue
            if receipt.recipient is not None:
                recipient = self._actor(receipt.recipient)
                if recipient.person != actor.person:
                    continue
            mine.append(receipt)
        return [{
            'receipt': receipt.id,
            'request': receipt.request,
            'released_at': receipt.released_at,
            'items': list(receipt.items),
            'versions': dict(receipt.versions),
        } for receipt in mine]

    def identity_and_disposition(self, custodian_id, record_id, at=None):
        """安全经办查询原身份依据与处置事实；期满退出可发状态后仍可查。"""
        custodian = self._actor(custodian_id)
        if custodian.role != 'custodian':
            raise Denied('只有安全经办可以查询处置底账')
        if at is not None:
            self.archive_expired(at)
        record = self._record(record_id)
        holds = [{
            'hold': hold.id,
            'reason': hold.reason,
            'active_from': hold.active_from,
            'released_at': hold.released_at,
            'archived_at': hold.archived_at,
        } for hold in self._holds_for(record_id)]
        receipts = [{
            'receipt': receipt.id,
            'request': receipt.request,
            'released_at': receipt.released_at,
            'version': receipt.versions.get(record_id),
        } for receipt in self.receipts if record_id in receipt.items]
        return {
            'record': record.id,
            'version': record.version,
            'owner': record.owner,
            'member': record.member,
            'retention_end': record.retention_end,
            'archived_at': self.archived.get(record_id),
            'holds': holds,
            'receipts': receipts,
        }
