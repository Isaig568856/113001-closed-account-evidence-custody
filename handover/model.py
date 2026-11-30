"""把 records/ 中的合成登记读成办理时使用的对象。"""
import json
from dataclasses import dataclass, field


class DataError(ValueError):
    """资料本身不满足登记约定。"""


@dataclass
class Record:
    id: str
    owner: str
    member: str
    version: str
    retention_end: float

    @property
    def label(self):
        return f'{self.id}@{self.version}'


@dataclass
class Hold:
    id: str
    record: str
    reason: str
    active_from: float
    released_at: float | None = None
    # 保全保留的是指定版本；缺省时按载入时的记录版本理解。
    version: str | None = None
    # 解除时才发现已到保管期、随即退出可发状态的分钟；只作处置事实留存。
    archived_at: float | None = None

    def active_at(self, minute):
        # 解除时刻不计入有效时段，因此生效时刻含、解除时刻不含。
        if minute < self.active_from:
            return False
        return self.released_at is None or minute < self.released_at

    def covers(self, version):
        return self.version is None or self.version == version

    def blocks(self, start, end):
        """派发从 start 办到 end 时，保全是否在发出前先到并应暂停该部分。

        保全和办理时段有重叠就算先到；在办理开始前已解除的保全不再暂停。
        """
        bound = self.released_at
        if self.active_from > end:
            return False
        if bound is not None and bound <= max(start, self.active_from):
            return False
        return True


@dataclass
class Request:
    id: str
    kind: str  # 'personal' | 'company'
    person: str | None
    organization: str | None
    by: str
    items: list[str]
    requested_at: float
    confirmed_at: float | None = None
    confirmed_by: str | None = None
    # 协会复核后批准的范围；None 表示按申请所列全部材料。
    approved_items: list[str] | None = None
    # 获批版本：记录号 -> 版本。确认时截取，派发时据此核对。
    versions: dict[str, str] = field(default_factory=dict)
    renewal_of: str | None = None
    renewed_by: str | None = None
    restates: str | None = None
    evidence: str | None = None

    @property
    def active(self):
        return self.confirmed_at is not None

    @property
    def scope(self):
        """获批办理的材料范围；没有另行批准时就是申请所列。"""
        return list(self.items) if self.approved_items is None else list(self.approved_items)

    def approved_version(self, item):
        return self.versions.get(item)


@dataclass
class Receipt:
    id: str
    request: str
    items: list[str]
    released_at: float
    custodian: str | None = None
    recipient: str | None = None
    versions: dict[str, str] = field(default_factory=dict)


@dataclass
class Actor:
    id: str
    member: str | None = None
    person: str | None = None
    role: str | None = None
    work_end: float | None = None
    proof: str | None = None
    verified_from: float | None = None
    until: float | None = None
    from_minute: float | None = None

    def proof_valid_at(self, minute):
        if not self.proof or self.verified_from is None:
            return False
        if minute < self.verified_from:
            return False
        return self.until is None or minute < self.until

    def work_valid_at(self, minute):
        """账号尚可操作原单位资料的时段；结束时刻不计入。"""
        if not self.member:
            return False
        if self.work_end is not None and minute >= self.work_end:
            return False
        return True

    def contact_valid_at(self, minute):
        # 只有登记为联系人、且没有另行登记本人核验的在册人员才可代表单位；
        # 账号的结束时刻不计入有效时段。
        if not self.member or not self.person:
            return False
        if self.proof or self.role:
            return False
        if self.from_minute is not None and minute < self.from_minute:
            return False
        return self.work_end is None or minute < self.work_end


@dataclass
class Ledger:
    actors: dict[str, Actor] = field(default_factory=dict)
    records: dict[str, Record] = field(default_factory=dict)
    holds: list[Hold] = field(default_factory=list)
    requests: dict[str, Request] = field(default_factory=dict)
    receipts: list[Receipt] = field(default_factory=list)


def _required(item, key, where):
    if key not in item:
        raise DataError(f'{where} 缺少字段 {key}')
    return item[key]


def _number(value, where):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise DataError(f'{where} 不是数字')
    return float(value)


def _minute_or_none(value, where):
    return None if value is None else _number(value, where)


def _ids(items, where):
    if not isinstance(items, list) or not items or not all(isinstance(i, str) and i for i in items):
        raise DataError(f'{where} 的 items 应为非空记录号数组')
    if len(set(items)) != len(items):
        raise DataError(f'{where} 的 items 含重复记录号')
    return list(items)


def _load(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, list):
        raise DataError(f'{path.name} 应为记录数组')
    seen = set()
    for item in data:
        if not isinstance(item, dict):
            raise DataError(f'{path.name} 含非对象记录')
        name = item.get('id')
        if not isinstance(name, str) or not name or name in seen:
            raise DataError(f'{path.name} 含无效或重复编号')
        seen.add(name)
    return data

def load(directory):
    """读入一组资料。文件缺失、编号重复或记录间引用不成立都拒绝载入。"""
    files = {name: _load(directory / f'{name}.json')
             for name in ('actors', 'records', 'requests')}
    ledger = Ledger()

    for item in files['actors']:
        where = f'actors/{item["id"]}'
        actor = Actor(
            id=item['id'],
            member=item.get('member'),
            person=item.get('person'),
            role=item.get('role'),
            work_end=_minute_or_none(item.get('work_end'), where),
            proof=item.get('proof'),
            verified_from=_minute_or_none(item.get('verified_from'), where),
            until=_minute_or_none(item.get('until'), where),
            from_minute=_minute_or_none(item.get('from_minute'), where),
        )
        ledger.actors[actor.id] = actor

    for item in files['records']:
        if 'record' in item:
            continue  # 争议保全在下一轮读入
        where = f'records/{item["id"]}'
        record = Record(
            id=item['id'],
            owner=_required(item, 'owner', where),
            member=_required(item, 'member', where),
            version=_required(item, 'version', where),
            retention_end=_number(_required(item, 'retention_end', where), where),
        )
        ledger.records[record.id] = record

    for item in files['records']:
        if 'record' not in item:
            continue
        where = f'records/{item["id"]}'
        hold = Hold(
            id=item['id'],
            record=_required(item, 'record', where),
            reason=_required(item, 'reason', where),
            active_from=_number(_required(item, 'active_from', where), where),
            released_at=_minute_or_none(item.get('released_at'), where),
            version=item.get('version'),
            archived_at=_minute_or_none(item.get('archived_at'), where),
        )
        if hold.record not in ledger.records:
            raise DataError(f'{where} 指向不存在的记录 {hold.record}')
        if hold.released_at is not None and hold.released_at < hold.active_from:
            raise DataError(f'{where} 的解除时间早于生效时间')
        ledger.holds.append(hold)

    for item in files['requests']:
        where = f'requests/{item["id"]}'
        if 'request' in item:
            receipt = Receipt(
                id=item['id'],
                request=_required(item, 'request', where),
                items=_ids(_required(item, 'items', where), where),
                released_at=_number(_required(item, 'released_at', where), where),
                custodian=item.get('custodian'),
                recipient=item.get('recipient'),
                versions=dict(item.get('versions') or {}),
            )
            ledger.receipts.append(receipt)
            continue
        if 'items' not in item:
            raise DataError(f'{where} 既不是申请也没有派发内容')
        if 'person' in item:
            kind, person, organization = 'personal', item['person'], None
        else:
            kind, person, organization = 'company', None, _required(item, 'organization', where)
        request = Request(
            id=item['id'],
            kind=kind,
            person=person,
            organization=organization,
            by=item.get('by', person),
            items=_ids(item['items'], where),
            requested_at=_number(_required(item, 'requested_at', where), where),
            confirmed_at=_minute_or_none(item.get('confirmed_at'), where),
            confirmed_by=item.get('confirmed_by'),
            approved_items=(list(item['approved_items'])
                            if item.get('approved_items') is not None else None),
            renewal_of=item.get('renewal_of'),
            renewed_by=item.get('renewed_by'),
            restates=item.get('restates'),
            evidence=item.get('evidence'),
        )
        ledger.requests[request.id] = request

    for request in ledger.requests.values():
        for record_id in request.items:
            record = ledger.records.get(record_id)
            if record is None:
                raise DataError(f'requests/{request.id} 指向不存在的记录 {record_id}')
            if request.kind == 'personal' and record.owner != request.person:
                raise DataError(f'requests/{request.id} 含不属于本人的记录 {record_id}')
            if request.kind == 'company' and record.member != request.organization:
                raise DataError(f'requests/{request.id} 含不属于该单位的记录 {record_id}')

    for receipt in ledger.receipts:
        request = ledger.requests.get(receipt.request)
        if request is None:
            raise DataError(f'requests/{receipt.id} 指向不存在的申请 {receipt.request}')
        for record_id in receipt.items:
            if record_id not in request.items:
                raise DataError(f'requests/{receipt.id} 派发了申请 {request.id} 未列出的记录 {record_id}')

    for request in ledger.requests.values():
        if request.renewal_of is None:
            continue
        if request.kind != 'personal':
            raise DataError(f'requests/{request.id} 只有本人可以续办')
        previous = ledger.requests.get(request.renewal_of)
        if previous is None:
            raise DataError(f'requests/{request.id} 指向不存在的原申请 {request.renewal_of}')
        if previous.kind != 'personal' or previous.person != request.person:
            raise DataError(f'requests/{request.id} 续办的不是本人申请')

    return ledger
