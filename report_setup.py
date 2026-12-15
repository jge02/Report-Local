import json
import re

def main(report_type: str, source: str, template: str = "") -> dict:
    period = {"日报":"day","周报":"week","月报":"month"}[report_type]
    mode = {"演示":"demo","GitHub":"github","邮箱":"mail","GitHub + 邮箱":"both"}[source]
    fmt = (template or "").replace("\r\n","\n")
    if not fmt.strip():
        now, later = {"日报":("今日","明日"),"周报":("本周","下周"),"月报":("本月","下月")}[report_type]
        fmt = ("# {{报告类型}} · {{统计周期}}\n\n## "+now+"进展\n{{工作进展}}\n\n## 沟通与决策\n{{沟通与决策}}"
               "\n\n## 风险与待确认事项\n{{风险与待确认事项}}\n\n## "+later+"计划\n{{后续计划}}")
    if len(fmt)>5000:
        raise ValueError("请将模板控制在 5000 字以内。")
    names = list(dict.fromkeys(x.strip() for x in re.findall(r"\{\{([^{}\n]{1,60})\}\}",fmt)))
    slots = [x for x in names if x and x not in ("报告类型","日期","统计周期","开始日期","结束日期")]
    if len(slots)>25:
        raise ValueError("请合并至 25 个以内的内容字段。")
    return {"period":period, "mode":mode, "fmt":fmt, "slots":json.dumps(slots,ensure_ascii=False)}
