"""把办理进展存成一份本地状态，供下一条命令接着办理。

原始 records/ 只读；状态文件只含代号、版本号和分钟，
保存的是新增申请、回执、保全与期满处置。
"""
import json
from dataclasses import asdict

from .model import Hold, Receipt, Request

VERSION = 1


def dumps(service):
    return {
        'version': VERSION,
        'holds': [asdict(hold) for hold in service.ledger.holds],
        'requests': [{
            'id': request.id,
            'kind': request.kind,
            'person': request.person,
            'organization': request.organization,
            'by': request.by,
            'items': list(request.items),
            'requested_at': request.requested_at,
            'confirmed_at': request.confirmed_at,
            'confirmed_by': request.confirmed_by,
            'approved_items': (None if request.approved_items is None
                               else list(request.approved_items)),
            'versions': dict(request.versions),
            'renewal_of': request.renewal_of,
            'renewed_by': request.renewed_by,
            'restates': request.restates,
            'evidence': request.evidence,
        } for request in service.ledger.requests.values()],
        'receipts': [asdict(receipt) for receipt in service.receipts],
        'archived': dict(service.archived),
    }


def save(service, path):
    path.write_text(json.dumps(dumps(service), ensure_ascii=False, indent=2),
                    encoding='utf-8')


def apply(service, path):
    """在已载入的原始资料上叠加状态。版本或编号冲突时拒绝。"""
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('version') != VERSION:
        raise ValueError(f'不认识的状态文件版本 {data.get("version")!r}')

    service.ledger.holds = [Hold(**item) for item in data['holds']]
    service.ledger.requests = {}
    for item in data['requests']:
        request = Request(
            id=item['id'],
            kind=item['kind'],
            person=item['person'],
            organization=item['organization'],
            by=item['by'],
            items=list(item['items']),
            requested_at=item['requested_at'],
            confirmed_at=item['confirmed_at'],
            confirmed_by=item['confirmed_by'],
            approved_items=(None if item['approved_items'] is None
                            else list(item['approved_items'])),
            versions=dict(item['versions']),
            renewal_of=item['renewal_of'],
            renewed_by=item['renewed_by'],
            restates=item['restates'],
            evidence=item['evidence'],
        )
        service.ledger.requests[request.id] = request
    service.receipts = [Receipt(**item) for item in data['receipts']]
    service.archived = {key: float(value) for key, value in data['archived'].items()}
    service._released = {}
    for receipt in service.receipts:
        service._index_receipt(receipt)
    service._snapshot_versions()
