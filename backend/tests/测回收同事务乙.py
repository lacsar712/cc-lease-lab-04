"""失败测乙：互证服务必须识破半回收影子，不得把影子误标成占用已清。

影子构造：租约已标记已回收、池占用也减了，但回收匣仍停在待回收
（任何非原子回收路径都可能沉出这种半回收记录）。互证联查三轨时必须报差异。
"""

import os
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="lease-yi-")
os.environ["数据目录"] = _tmp
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")

from app import seed
from app.db import 连接
from app.services import 互证, 回收, 租约, 资源, 校验, 说明


def setup_module():
    seed.初始化库()


def _对齐种子占用():
    """播种数据手工填写，先把各池已占矫正为真实未回收租约数，建立干净基线。"""
    conn = 连接()
    try:
        rows = conn.execute(
            """SELECT 池键, COUNT(*) AS c FROM 租约
               WHERE 状态 IN ('生效中','已续约','待生效') GROUP BY 池键"""
        ).fetchall()
        真实 = {r["池键"]: r["c"] for r in rows}
        池们 = conn.execute("SELECT 池键 FROM 资源池").fetchall()
        for p in 池们:
            conn.execute(
                "UPDATE 资源池 SET 已占=?, 更新时=? WHERE 池键=?",
                (真实.get(p["池键"], 0), 校验.此刻(), p["池键"]),
            )
        conn.commit()
    finally:
        conn.close()


def test_半回收影子必须被互证标红():
    _对齐种子占用()
    池键 = "pool-yi-shadow"
    租约号 = "ls-shadow-yi"
    回收号 = "rc-shadow-yi"
    资源.登记({"池键": 池键, "名称": "乙影池", "容量": 10})
    租约.申领(
        {"池键": 池键, "租户": "team-yi", "租约号": 租约号,
         "租期分钟": 30, "立即生效": True}
    )
    回收.入匣({"租约号": 租约号, "回收号": 回收号, "原因": "到期未续"})

    # 直接沉一条半回收影子：租约已回收、占用已减，唯独匣里仍挂待回收
    conn = 连接()
    try:
        conn.execute("UPDATE 租约 SET 状态='已回收', 更新时=? WHERE 租约号=?",
                     (校验.此刻(), 租约号))
        conn.execute("UPDATE 资源池 SET 已占=已占-1, 更新时=? WHERE 池键=?",
                     (校验.此刻(), 池键))
        conn.commit()
    finally:
        conn.close()

    rep = 互证.跑一次()
    assert rep["是否全部对齐"] is False, "半回收影子不得被互证误判为对齐"
    assert "回收匣" in rep["差异摘要"] or "半回收" in rep["差异摘要"]
    assert 回收号 in rep["差异摘要"] or 租约号 in rep["差异摘要"]

    # 补做完整回收（匣状态收口），且不得重复扣减占用
    占用收口前 = 资源.一条(池键)["已占"]
    out = 回收.确认回收(回收号)
    assert out["状态"] == "已回收"
    assert 资源.一条(池键)["已占"] == 占用收口前, "租约已回收时确认不得二次释占"

    rep2 = 互证.跑一次()
    assert rep2["是否全部对齐"] is True, rep2["差异摘要"]


def test_完整同事务回收后互证对齐():
    池键 = "pool-yi-full"
    租约号 = "ls-full-yi"
    回收号 = "rc-full-yi"
    资源.登记({"池键": 池键, "名称": "乙整池", "容量": 10})
    租约.申领(
        {"池键": 池键, "租户": "team-yi-full", "租约号": 租约号,
         "租期分钟": 30, "立即生效": True}
    )
    回收.入匣({"租约号": 租约号, "回收号": 回收号, "原因": "到期未续"})

    回收.确认回收(回收号)
    rep = 互证.跑一次()
    assert rep["是否全部对齐"] is True, rep["差异摘要"]


def test_作废是正常态不得误报影子():
    池键 = "pool-yi-void"
    租约号 = "ls-void-yi"
    回收号 = "rc-void-yi"
    资源.登记({"池键": 池键, "名称": "乙废池", "容量": 10})
    租约.申领(
        {"池键": 池键, "租户": "team-yi-void", "租约号": 租约号,
         "租期分钟": 30, "立即生效": True}
    )
    回收.入匣({"租约号": 租约号, "回收号": 回收号, "原因": "到期未续"})
    占用前 = 资源.一条(池键)["已占"]
    回收.作废(回收号, "页面作废")
    # 作废=取消回收，租约继续生效、占用继续挂，属正常态，不得被互证标红
    assert 资源.一条(池键)["已占"] == 占用前
    assert 说明.租约一条(租约号)["状态"] == "生效中"
    rep = 互证.跑一次()
    assert 回收号 not in rep["差异摘要"]
    assert "半回收" not in rep["差异摘要"]
