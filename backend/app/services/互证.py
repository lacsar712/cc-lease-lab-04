from __future__ import annotations

from app.db import 连接
from app.services import 校验, 说明


def 跑一次() -> dict:
    conn = 连接()
    try:
        租约总数 = conn.execute("SELECT COUNT(*) FROM 租约").fetchone()[0]
        生效 = conn.execute(
            "SELECT COUNT(*) FROM 租约 WHERE 状态 IN ('生效中','已续约')"
        ).fetchone()[0]
        待回收 = conn.execute("SELECT COUNT(*) FROM 回收匣 WHERE 状态='待回收'").fetchone()[0]
        池已占合计 = conn.execute("SELECT COALESCE(SUM(已占),0) FROM 资源池").fetchone()[0]
        占用按租约 = conn.execute(
            "SELECT COUNT(*) FROM 租约 WHERE 状态 IN ('生效中','已续约','待生效')"
        ).fetchone()[0]
        差异 = []
        if int(池已占合计) != int(占用按租约):
            差异.append(f"池已占合计 {池已占合计} 与未回收租约数 {占用按租约} 不一致")
        禁用池租约 = conn.execute(
            """SELECT l.租约号 FROM 租约 l JOIN 资源池 p ON l.池键=p.池键
               WHERE p.启用=0 AND l.状态 IN ('生效中','已续约')"""
        ).fetchall()
        if 禁用池租约:
            差异.append(
                "禁用池仍有生效租约: " + ",".join(r["租约号"] for r in 禁用池租约)
            )
        待生效过期 = conn.execute(
            """SELECT 租约号 FROM 租约 WHERE 状态='待生效'
               AND 到期时刻 < datetime('now')"""
        ).fetchall()
        if 待生效过期:
            差异.append("待生效但已过期: " + ",".join(r["租约号"] for r in 待生效过期))
        # 三轨联查：回收匣状态与租约状态必须同口径，半回收影子一律标红。
        # 待回收+生效、已作废+生效、已回收+已回收均为正常态，不报差异。
        半回收 = conn.execute(
            """SELECT r.回收号, r.租约号, r.状态 AS 匣状态, l.状态 AS 约状态
               FROM 回收匣 r JOIN 租约 l ON l.租约号=r.租约号
               WHERE (r.状态='已回收' AND l.状态!='已回收')
                  OR (r.状态!='已回收' AND l.状态='已回收')"""
        ).fetchall()
        for r in 半回收:
            差异.append(
                "半回收影子: 回收单" + r["回收号"] + " 租约" + r["租约号"]
                + " 匣=" + r["匣状态"] + " 约=" + r["约状态"]
            )
        已回收缺匣 = conn.execute(
            """SELECT l.租约号 FROM 租约 l
               WHERE l.状态='已回收' AND NOT EXISTS(
                 SELECT 1 FROM 回收匣 r WHERE r.租约号=l.租约号 AND r.状态='已回收')"""
        ).fetchall()
        for r in 已回收缺匣:
            差异.append("已回收租约缺少已回收匣记录: " + r["租约号"])
        对齐 = len(差异) == 0
        结论 = "租账互证通过" if 对齐 else "租账互证发现差异"
        摘要 = "；".join(差异) if 差异 else "资源池占用与租约台账一致"
        时刻 = 校验.此刻()
        conn.execute(
            """INSERT INTO 互证报告(时刻,结论,差异摘要,租约总数,生效中数,待回收数,池已占合计,是否对齐)
               VALUES (?,?,?,?,?,?,?,?)""",
            (时刻, 结论, 摘要, 租约总数, 生效, 待回收, 池已占合计, 1 if 对齐 else 0),
        )
        报告号 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO 操作留痕(时刻,操作,详情) VALUES (?,?,?)",
            (时刻, "跑租账互证", 摘要),
        )
        conn.commit()
        明细 = {
            "报告号": 报告号,
            "时刻": 时刻,
            "结论": 结论,
            "差异摘要": 摘要,
            "是否全部对齐": 对齐,
            "租约总数": 租约总数,
            "生效中数": 生效,
            "待回收数": 待回收,
            "池已占合计": 池已占合计,
            "按租约计占用": 占用按租约,
        }
        return 明细
    finally:
        conn.close()