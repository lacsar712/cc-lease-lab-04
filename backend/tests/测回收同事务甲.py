"""失败测甲：确认回收与池占用释占必须同一事务。

反例构造：在匣状态翻转之后、事务提交之前注入故障。
- 同事务实现：整笔回滚，匣仍待回收、租约未回收、池占用一格不少，可干净重试。
- 旧的多连接分别提交实现：租约已回收、池已减但匣回滚，留下半回收裂口。
"""

import os
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="lease-jia-")
os.environ["数据目录"] = _tmp
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")

import pytest

from app import seed
from app.db import 连接
from app.services import 回收, 租约, 资源, 说明


def setup_module():
    seed.初始化库()


def _造逾期单(后缀: str):
    池键 = f"pool-jia-{后缀}"
    租约号 = f"ls-overdue-jia-{后缀}"
    回收号 = f"rc-overdue-jia-{后缀}"
    资源.登记({"池键": 池键, "名称": f"甲池{后缀}", "容量": 10})
    租约.申领(
        {
            "池键": 池键,
            "租户": f"team-jia-{后缀}",
            "租约号": 租约号,
            "租期分钟": 30,
            "立即生效": True,
        }
    )
    回收.入匣({"租约号": 租约号, "回收号": 回收号, "原因": "到期未续"})
    return 回收号, 租约号, 池键


def test_确认回收与释占同一事务提交():
    回收号, 租约号, 池键 = _造逾期单("one")
    占用前 = 资源.一条(池键)["已占"]

    out = 回收.确认回收(回收号)

    占用后 = 资源.一条(池键)["已占"]
    assert out["状态"] == "已回收"
    assert 占用后 == 占用前 - 1, "确认回收必须当场把池占用减一"
    assert 说明.租约一条(租约号)["状态"] == "已回收"
    conn = 连接()
    try:
        指纹 = conn.execute(
            "SELECT * FROM 操作留痕 WHERE 操作='确认回收释占' AND 详情 LIKE ?",
            (f"%{回收号}%",),
        ).fetchall()
    finally:
        conn.close()
    assert 指纹, "联查释占指纹必须写入旁路留痕册"
    assert any(池键 in r["详情"] for r in 指纹)


def test_提交前故障不得留下半回收(monkeypatch):
    回收号, 租约号, 池键 = _造逾期单("two")
    占用前 = 资源.一条(池键)["已占"]

    def _炸(*_a, **_kw):
        raise RuntimeError("模拟事务提交前故障")

    # 故障点落在匣翻转之后、提交之前：同事务实现应整笔回滚
    monkeypatch.setattr(资源, "释占一格", _炸)
    with pytest.raises(RuntimeError):
        回收.确认回收(回收号)

    # 同事务原子性：要么全成，要么全不成
    conn = 连接()
    try:
        匣 = conn.execute("SELECT 状态 FROM 回收匣 WHERE 回收号=?", (回收号,)).fetchone()
        约 = conn.execute("SELECT 状态 FROM 租约 WHERE 租约号=?", (租约号,)).fetchone()
    finally:
        conn.close()
    assert 匣["状态"] == "待回收", "故障后回收匣不得停在已回收"
    assert 约["状态"] != "已回收", "故障后租约不得被标记回收"
    assert 资源.一条(池键)["已占"] == 占用前, "故障后池占用不得被扣减"

    # 原样重试可一次做成，释占恰好一次
    monkeypatch.undo()
    out = 回收.确认回收(回收号)
    assert out["状态"] == "已回收"
    assert 资源.一条(池键)["已占"] == 占用前 - 1
    assert 说明.租约一条(租约号)["状态"] == "已回收"
