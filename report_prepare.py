import json
import re
from datetime import datetime

def main(body: str, report_type: str, source: str, fmt: str, slots: str) -> dict:
    def failed(reason):
        message = "未生成报告。" + reason
        return {"prompt":"", "fmt":message, "info":report_type+" · "+source+" · "+message,
                "has_records":"no", "empty":message, "warning":""}

    hint = "请重新采集。"
    raw = body
    for _ in range(2):
        if not isinstance(raw,str):
            break
        text = raw.strip().lstrip("\ufeff").strip()
        if not text:
            return failed("采集结果为空。"+hint)
        if text.startswith("<"):
            return failed("采集结果为网页或代理错误页，未收到记录。"+hint)
        try:
            raw = json.loads(text)
        except (ValueError,RecursionError):
            return failed("采集结果不是有效的 JSON。"+hint)
    if not isinstance(raw,dict):
        return failed("采集结果缺少 JSON 对象。"+hint)
    if not isinstance(raw.get("rows"),list) or not all(k in raw for k in ("start","end")):
        return failed("采集结果需包含 start、end 和 rows。"+hint)
    try:
        start,end = datetime.fromisoformat(raw["start"]),datetime.fromisoformat(raw["end"])
        if not start.tzinfo or not end.tzinfo or start>end:
            raise ValueError()
    except (TypeError,ValueError):
        return failed("采集结果中的起止时间或时区无效，请重新采集。")
    if raw.get("report_type",report_type)!=report_type or raw.get("source",source)!=source:
        return failed("采集数据与所选的报告类型或信息来源不一致，请按当前选项重新采集。")
    start_day,end_day = start.date().isoformat(),end.date().isoformat()
    span = end_day if start_day==end_day else start_day+" 至 "+end_day
    fixed={"日期":end_day,"开始日期":start_day,"结束日期":end_day,"统计周期":span,"报告类型":report_type}
    fmt=re.sub(r"\{\{([^{}\n]{1,60})\}\}",lambda m:fixed.get(m[1].strip(),m[0]),fmt)
    warnings=raw.get("warnings",[])
    if not isinstance(warnings,list) or not all(isinstance(x,str) for x in warnings):
        return failed("采集结果的 warnings 字段格式有误。")
    warnings=warnings.copy()
    data=[]
    length=0
    for row in reversed(raw["rows"]):
        try:
            t=datetime.fromisoformat(row["time"])
            if not t.tzinfo or row["source"] not in ("GitHub","邮箱") or not isinstance(row["text"],str):
                raise ValueError()
        except (KeyError,TypeError,ValueError):
            return failed("采集记录的时间、来源或内容格式有误，请重新采集。")
        if not start<=t<=end:
            continue
        line=[t.strftime("%m-%d %H:%M"),row["source"],row["text"][:550]]
        if length+len(line[2])+50>23500:
            warnings.append("素材超出长度限制，仅保留较新的记录。")
            break
        length+=len(line[2])+50
        data.append(line)
    data.reverse()
    n=sum(1 for x in data if x[1]=="GitHub")
    info=f"{report_type} · {span}（截至北京时间 {end:%H:%M}） · {source} · 采用 GitHub {n} 条，邮件 {len(data)-n} 封"
    if warnings:
        info+="\n注意："+" ".join(warnings)
    names=json.loads(slots)
    payload={"报告类型":report_type,"统计周期":span,"模板":fmt,"需要填写的字段":names,
             "输出模式":"字段 JSON" if names else "完整 Markdown","素材（时间、渠道、事实）":data}
    empty="未取得可用记录，请检查采集说明。" if warnings else "本周期未检索到符合条件的记录。"
    return {"prompt":json.dumps(payload,ensure_ascii=False),"fmt":fmt,"info":info,
            "has_records":"yes" if data else "no","empty":empty,"warning":" ".join(warnings)}
