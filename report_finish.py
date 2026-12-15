import re
import json

def main(answer: str, fmt: str, slots: str, info: str, source: str, has_records: str, warning: str) -> dict:
    names=json.loads(slots)
    answer=answer.strip()
    if has_records=="no":
        result=re.sub(r"\{\{([^{}\n]{1,60})\}\}",lambda m:answer,fmt) if names else answer
    elif names:
        try:
            obj=json.loads(answer[answer.index("{"):answer.rindex("}")+1])
            if not isinstance(obj,dict) or not any(k in obj for k in names):
                raise ValueError()
        except Exception:
            raise ValueError("模型未返回模板所需的 JSON 对象。请换用支持 JSON 的对话模型或重新运行 。")
        def fill(m):
            v=obj.get(m[1].strip())
            return v.strip() if isinstance(v,str) and v.strip() else "暂无记录"
        result=re.sub(r"\{\{([^{}\n]{1,60})\}\}",fill,fmt)
        if any(not isinstance(obj.get(k),str) or not obj[k].strip() for k in names):
            info+="\n模型未完整返回全部字段，缺失位置已标为暂无记录，请核对。"
    else:
        result=re.sub(r"^"+chr(96)*3+r"(?:md|markdown)?\s*\n|\n"+chr(96)*3+"$", "", answer)
    if not result.strip():
        raise ValueError("模型未输出有效内容。")
    prefix=""
    if source=="演示":
        prefix="> 演示数据 · 以下内容为虚构示例\n\n"
    if warning:
        prefix+="> 采集提示："+warning+"\n\n"
    return {"report":prefix+result,"coverage":info}
