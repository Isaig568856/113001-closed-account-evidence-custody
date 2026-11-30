"""办理入口。用法见 README。"""
import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from handover import DataError, Denied, Rejected, Service
from handover import state


def _dump(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _outcome(outcome):
    return {
        'receipt': asdict(outcome.receipt) if outcome.receipt else None,
        'released': outcome.released,
        'paused': [asdict(pause) for pause in outcome.paused],
    }


def build_parser():
    parser = argparse.ArgumentParser(
        prog='handover', description='退会账号资料托管与限案归还的本地办理')
    parser.add_argument('--directory', type=Path,
                        default=Path(__file__).parent / 'records',
                        help='存放 actors/records/requests 的目录')
    parser.add_argument('--state', type=Path,
                        help='办理状态文件；存在则接着上次办理，否则从原始资料开始')
    actions = parser.add_subparsers(dest='action', required=True)

    dispatch = actions.add_parser('dispatch', help='受托方领取时核对并派发')
    dispatch.add_argument('--request', required=True)
    dispatch.add_argument('--at', type=float, required=True)
    dispatch.add_argument('--custodian', required=True)
    dispatch.add_argument('--recipient', required=True)
    dispatch.add_argument('--started-at', type=float,
                          help='派发开始办理的分钟；早于 --at 表示正在办理中')

    renew = actions.add_parser('renew', help='本人重新核验后续办原申请')
    renew.add_argument('--request', required=True)
    renew.add_argument('--at', type=float, required=True)
    renew.add_argument('--items', nargs='+', help='只续办其中几项；默认全部')

    restate = actions.add_parser('restate', help='接替联系人重申单位申请')
    restate.add_argument('--request', required=True)
    restate.add_argument('--by', required=True)
    restate.add_argument('--at', type=float, required=True)
    restate.add_argument('--items', nargs='+')

    review = actions.add_parser('review', help='协会复核身份与材料范围')
    review.add_argument('--request', required=True)
    review.add_argument('--by', required=True)
    review.add_argument('--at', type=float, required=True)
    review.add_argument('--items', nargs='+', help='批准的范围；默认申请所列全部')

    hold = actions.add_parser('add-hold', help='登记争议保全')
    hold.add_argument('--record', required=True)
    hold.add_argument('--reason', required=True)
    hold.add_argument('--from', dest='active_from', type=float, required=True)
    hold.add_argument('--hold', dest='hold_id')
    hold.add_argument('--version')

    release = actions.add_parser('release-hold', help='解除争议保全')
    release.add_argument('--hold', required=True)
    release.add_argument('--at', type=float)

    archive = actions.add_parser('archive-expired', help='让期满未保全材料退出可发状态')
    archive.add_argument('--at', type=float, required=True)

    mine = actions.add_parser('released-to', help='本人查询实际发出的副本范围')
    mine.add_argument('--actor', required=True)

    ledger = actions.add_parser('disposition', help='安全经办查询原身份依据与处置事实')
    ledger.add_argument('--custodian', required=True)
    ledger.add_argument('--record', required=True)
    ledger.add_argument('--at', type=float)

    return parser


def main(argv=None):
    options = build_parser().parse_args(argv)
    try:
        service = Service.from_directory(options.directory)
        if options.state and options.state.exists():
            state.apply(service, options.state)
        if options.action == 'dispatch':
            _dump(_outcome(service.dispatch(
                options.request, options.at, options.custodian,
                options.recipient, started_at=options.started_at)))
        elif options.action == 'renew':
            _dump(asdict(service.renew_personal(
                options.request, options.at, items=options.items)))
        elif options.action == 'restate':
            _dump(asdict(service.restate_company(
                options.request, options.by, options.at, items=options.items)))
        elif options.action == 'review':
            _dump(asdict(service.review(
                options.request, options.by, options.at, items=options.items)))
        elif options.action == 'add-hold':
            _dump(asdict(service.add_hold(
                options.record, options.reason, options.active_from,
                hold_id=options.hold_id, version=options.version)))
        elif options.action == 'release-hold':
            _dump(asdict(service.release_hold(options.hold, options.at)))
        elif options.action == 'archive-expired':
            _dump(service.archive_expired(options.at))
        elif options.action == 'released-to':
            _dump(service.released_to(options.actor))
        elif options.action == 'disposition':
            _dump(service.identity_and_disposition(
                options.custodian, options.record, at=options.at))
        if options.state:
            state.save(service, options.state)
    except (DataError, Denied, Rejected, OSError, json.JSONDecodeError,
            ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
