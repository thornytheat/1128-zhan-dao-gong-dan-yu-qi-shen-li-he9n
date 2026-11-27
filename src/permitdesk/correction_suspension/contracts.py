"""补正暂停认定的业务字段。"""
from dataclasses import asdict, dataclass
from typing import Self


COLUMN_LABELS = {
    'permit': '许可单号',
    'notice_issued': '补正告知分钟',
    'notice_deadline': '补正期限分钟',
    'delivered': '材料送达分钟',
    'materials': '送达材料',
    'intake_version': '送达对应受理修订',
    'recorded': '补正记录入账分钟',
}


@dataclass(frozen=True, slots=True)
class CorrectionRecord:
    """一条补正告知与送达记录。

    ``recorded`` 是该补正记录进入台账并对外可见的分钟，用于判定迟到的补正
    能否回溯已经对外发布的逾期结论。
    """

    permit: str
    notice_issued: int
    notice_deadline: int
    delivered: int
    materials: tuple
    intake_version: int
    recorded: int

    def __post_init__(self):
        if not isinstance(self.permit, str) or not self.permit.strip():
            raise ValueError("补正许可单号缺失")
        for name, value in (("补正告知分钟", self.notice_issued),
                            ("补正期限分钟", self.notice_deadline),
                            ("材料送达分钟", self.delivered),
                            ("补正记录入账分钟", self.recorded)):
            if type(value) is not int or not 0 <= value <= 50000:
                raise ValueError(f"{name}越界")
        if self.notice_issued > self.delivered:
            raise ValueError("补正送达早于告知")
        if self.notice_deadline < self.notice_issued:
            raise ValueError("补正期限早于告知")
        if not isinstance(self.materials, tuple):
            raise ValueError("送达材料须为序列")
        if any(not isinstance(item, str) or not item.strip() for item in self.materials):
            raise ValueError("送达材料名称无效")
        if type(self.intake_version) is not int or not 1 <= self.intake_version <= 150:
            raise ValueError("送达对应受理修订越界")

    @classmethod
    def parse(cls, row: dict) -> Self:
        try:
            permit = row["permit"]
            permit = permit.strip() if isinstance(permit, str) else permit
            notice_issued = row["notice_issued"]
            notice_deadline = row["notice_deadline"]
            delivered = row["delivered"]
            materials = tuple(row["materials"])
            intake_version = row["intake_version"]
            recorded = row["recorded"]
        except (KeyError, TypeError) as error:
            raise ValueError(f"缺少可用的业务字段 {error}") from error
        return cls(
            permit=permit,
            notice_issued=notice_issued,
            notice_deadline=notice_deadline,
            delivered=delivered,
            materials=tuple(sorted({item.strip() for item in materials if isinstance(item, str)})),
            intake_version=intake_version,
            recorded=recorded,
        )

    def signature(self) -> tuple:
        """同一工单补齐同一批材料重跑时按此签名去重。"""
        return (self.permit, self.intake_version, self.notice_issued,
                self.notice_deadline, self.delivered, self.materials)

    def as_record(self) -> dict:
        return asdict(self)
