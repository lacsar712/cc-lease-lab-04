"""失败测丙（争用）：两名操作员同时确认同一张逾期回收单。

不做行级抢占时两边都会读到“待回收”并各自成功，池占用被减两次、
释占留痕写两条。同事务轨以写锁 + 条件更新串行化：恰好一成一拒，
占用只减一次，释占指纹只写一条。
"""

import os
import tempfile
import threading
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="lease-bing-")
os.environ["数据目录"] = _tmp
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")

from app import seed
from app.db import 连接
from app.services import 回收, 租约, 资源


def setup_module():
    seed.初始化库()


def test_双会话同时确认同一单只释占一次():
    池键 = "pool-bing"
    租约号 = "ls-overdue-bing"
    回收号 = "rc-overdue-bing"
    资源.登记({"池键": 池键, "名称": "丙池", "容量": 10})
    租约.申领(
        {"池键": 池键, "租户": "team-bing", "租约号": 租约号,
         "租期分钟": 30, "立即生效": True}
    )
    回收.入匣({"租约号": 租约号, "回收号": 回收号, "原因": "到期未续"})
    占用前 = 资源.一条(池键)["已占"]

    结果 = []
    开始 = threading.Event()

    def 操作员():
        开始.wait(5)
        try:
            out = 回收.确认回收(回收号)
            结果.append(("ok", out["状态"]))
        except Exception as e:  # noqa: BLE001 - 争用下被拒应转成明确业务错误
            结果.append(("err", str(e)))

    t1 = threading.Thread(target=操作员)
    t2 = threading.Thread(target=操作员)
    t1.start()
    t2.start()
    开始.set()
    t2.join(20)
    t1.join(20)

    assert len(结果) == 2
    成功 = [r for r in 结果 if r[0] == "ok"]
    被拒 = [r for r in 结果 if r[0] == "err"]
    assert len(成功) == 1, f"同一回收单只能确认成功一次，实际: {结果}"
    assert len(被拒) == 1, f"重复确认必须被拒回刷，实际: {结果}"
    assert any("重复" in r[1] or "待回收" in r[1] for r in 被拒)

    assert 资源.一条(池键)["已占"] == 占用前 - 1, "争用下占用必须恰好减一"
    conn = 连接()
    try:
        匣 = conn.execute("SELECT 状态 FROM 回收匣 WHERE 回收号=?", (回收号,)).fetchone()
        约 = conn.execute("SELECT 状态 FROM 租约 WHERE 租约号=?", (租约号,)).fetchone()
        指纹数 = conn.execute(
            "SELECT COUNT(*) FROM 操作留痕 WHERE 操作='确认回收释占' AND 详情 LIKE ?",
            (f"%{回收号}%",),
        ).fetchone()[0]
    finally:
        conn.close()
    assert 匣["状态"] == "已回收"
    assert 约["状态"] == "已回收"
    assert 指纹数 == 1, "释占指纹双写即双释占，必须只留一条"
