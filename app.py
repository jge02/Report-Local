import os,json,sys,webbrowser
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
from dotenv import dotenv_values
import httpx
import collector,report_setup,report_prepare,report_finish

ROOT=Path(__file__).resolve().parent
ENV=ROOT/".env"


OLD=ROOT.parent/"Dify-Cloud"/".env"
FIELDS={"DEEPSEEK_API_KEY":"DeepSeek API Key","DEEPSEEK_MODEL":"模型",
        "GH_REPOS":"仓库  ·  owner/repo","GH_AUTHOR":"GitHub 登录名","GH_TOKEN":"GitHub 只读令牌","GH_BRANCH":"分支（可选）",
        "IMAP_HOST":"邮箱服务器","IMAP_PORT":"TLS 端口","IMAP_USER":"邮箱账号","IMAP_PASSWORD":"邮箱授权码",
        "IMAP_FOLDER":"收件箱","IMAP_SENT":"已发送文件夹（可选）","MAIL_BODY":"读取正文  ·  1 是 / 0 否","MAIL_KEYWORDS":"关键词（可选）"}
DEFAULT={"DEEPSEEK_MODEL":"deepseek-flash","IMAP_HOST":"imap.qq.com","IMAP_PORT":"993","IMAP_FOLDER":"INBOX","MAIL_BODY":"1"}
def settings():
    cfg={k:os.getenv(k,DEFAULT.get(k,"")) for k in FIELDS}
    for file in [OLD,ENV]:
        if file.is_file():
            for k,v in dotenv_values(file,encoding="utf-8-sig",interpolate=False).items():
                if k in cfg and (file==ENV or (k not in ("DEEPSEEK_MODEL","DEEPSEEK_API_KEY") and v)):
                    cfg[k]=v or ""
    return cfg

def save_config(values):
    def quote(val):return "'"+val.replace("\\","\\\\").replace("'","\\'")+"'"
    ENV.write_text("".join(k+"="+quote(values[k].strip())+"\n" for k in FIELDS),encoding="utf8")

def collect(kind,source,fmt):
    cfg=settings()
    for k,v in cfg.items():
        if not k.startswith("DEEPSEEK"):os.environ[k]=v
    opts=report_setup.main(kind,source,fmt)
    raw=collector.collect(opts["period"],opts["mode"],datetime.now(collector.CST))
    data=report_prepare.main(raw,kind,source,opts["fmt"],opts["slots"])
    return data,opts["slots"],source

def generate(bundle):
    data,slots,source=bundle
    if data["has_records"]!="yes":raise ValueError(data["empty"])
    cfg=settings()
    key=cfg["DEEPSEEK_API_KEY"].strip()
    if not key or not key.isascii() or any(x.isspace() for x in key):
        raise ValueError("请先在「账号设置」填写有效的 DeepSeek API Key。")
    body={"model":cfg["DEEPSEEK_MODEL"] or "deepseek-flash","stream":False,
          "thinking":{"type":"disabled"},"max_tokens":5000,
          "messages":[{"role":"system","content":(ROOT/"instructions.txt").read_text(encoding="utf8")},
                      {"role":"user","content":data["prompt"]}]}
    if json.loads(slots):body["response_format"]={"type":"json_object"}
    try:
        response=httpx.post("https://api.deepseek.com/chat/completions",
             headers={"Authorization":"Bearer "+key},json=body,timeout=httpx.Timeout(150,connect=15),follow_redirects=False)
    except httpx.HTTPError:
        raise ValueError("连接 DeepSeek 失败或已超时，请检查网络。") from None
    if response.status_code!=200:
        tip={401:"请核对 DeepSeek API Key。",402:"请检查 DeepSeek 账户余额。",429:"请求过于频繁，请稍后重试。",
             400:"请检查模型名称与输入长度。",422:"请检查模型与输出格式。",503:"服务繁忙，请稍后再试。"}
        raise ValueError(f"DeepSeek HTTP {response.status_code} · "+tip.get(response.status_code,"请核对模型与服务状态。"))
    try:
        choice=response.json()["choices"][0]
        answer=choice["message"]["content"]
        if not isinstance(answer,str) or not answer.strip() or choice.get("finish_reason")=="length":
            raise ValueError()
    except (KeyError,IndexError,TypeError,ValueError):
        raise ValueError("模型返回内容为空或被截断，请缩短模板或减少素材。") from None
    return report_finish.main(answer,data["fmt"],slots,data["info"],source,"yes",data["warning"])

def main():
    root=tk.Tk()
    root.title("工作报告  ·  DeepSeek")
    root.geometry("990x700")
    root.minsize(830,560)
    root.configure(bg="#F2F5F8")
    style=ttk.Style()
    style.theme_use("clam")
    style.configure(".",font=("Microsoft YaHei UI",10),background="#F2F5F8",foreground="#163047")
    style.configure("TButton",padding=(12,7),background="#E2EAF1",borderwidth=0)
    style.configure("Go.TButton",background="#08675C",foreground="white")
    style.map("Go.TButton",background=[("active","#09544D"),("disabled","#91A4AA")])
    style.configure("TCombobox",padding=6)
    root.columnconfigure(0,weight=1)
    root.rowconfigure(2,weight=1)
    top=ttk.Frame(root)
    top.grid(row=0,column=0,sticky="ew",padx=22,pady=(19,12))
    ttk.Label(top,text="工作报告",font=("Microsoft YaHei UI",19,"bold")).pack(side="left")
    ttk.Label(top,text="   DeepSeek   /   本地采集",foreground="#507185").pack(side="left",pady=(8,0))
    cfg=settings()
    status=tk.StringVar(value="在账号设置中填写 DeepSeek API Key 和 GitHub 仓库。邮箱可单独采集。" if not cfg["DEEPSEEK_API_KEY"] else "选择报告周期和信息来源，确认模板后生成。")
    def config():
        win=tk.Toplevel(root)
        win.title("账号设置")
        win.configure(bg="#F2F5F8")
        win.transient(root)
        win.grab_set()
        values=settings()
        entries={}
        for i,(k,title) in enumerate(FIELDS.items()):
            ttk.Label(win,text=title).grid(row=i,column=0,sticky="w",padx=15,pady=4)
            secret=k in ("DEEPSEEK_API_KEY","GH_TOKEN","IMAP_PASSWORD")
            e=ttk.Entry(win,width=46,show="•" if secret else "")
            e.insert(0,values[k])
            e.grid(row=i,column=1,padx=(0,16),pady=3)
            entries[k]=e
        ttk.Label(win,text="仅保存在本机 .env 明文文件中，请勿分享。多个仓库或关键词以英文逗号分隔。",font=("Microsoft YaHei UI",9)).grid(row=15,columnspan=2,pady=8)
        def commit():
            try:save_config({k:e.get() for k,e in entries.items()})
            except OSError:
                messagebox.showerror("无法保存","请检查目录权限。",parent=win)
                return
            win.destroy()
            status.set("配置已保存。下一次生成时生效。")
        ttk.Button(win,text="获取 DeepSeek 密钥",command=lambda:webbrowser.open("https://platform.deepseek.com/api_keys")).grid(row=16,column=0,padx=15,pady=10)
        ttk.Button(win,text="保存设置",style="Go.TButton",command=commit).grid(row=16,column=1,sticky="e",padx=15,pady=10)
    settings_btn=ttk.Button(top,text="账号设置",command=config)
    settings_btn.pack(side="right")
    toolbar=ttk.Frame(root)
    toolbar.grid(row=1,column=0,sticky="ew",padx=22,pady=(0,16))
    kind=tk.StringVar(value="日报")
    source=tk.StringVar(value="GitHub + 邮箱" if cfg["GH_REPOS"] else "邮箱")
    selects=[]
    for label,var,choices,w in [("周期",kind,["日报","周报","月报"],8),("来源",source,["GitHub + 邮箱","GitHub","邮箱"],17)]:
        ttk.Label(toolbar,text=label).pack(side="left",padx=(0,6))
        box=ttk.Combobox(toolbar,values=choices,textvariable=var,width=w,state="readonly")
        box.pack(side="left",padx=(0,20))
        selects.append(box)
    panes=ttk.Frame(root)
    panes.grid(row=2,column=0,sticky="nsew",padx=22)
    panes.rowconfigure(1,weight=1)
    panes.columnconfigure(0,weight=2)
    panes.columnconfigure(1,weight=3)
    ttk.Label(panes,text="我的模板",font=("Microsoft YaHei UI",11,"bold")).grid(row=0,column=0,sticky="w",pady=6)
    heading=tk.StringVar(value="生成结果")
    ttk.Label(panes,textvariable=heading,font=("Microsoft YaHei UI",11,"bold")).grid(row=0,column=1,sticky="w",pady=6)
    def editor(i):
        widget=ScrolledText(panes,width=30,height=12,wrap="word",font=("Microsoft YaHei UI",11),padx=13,pady=12,
                            relief="flat",borderwidth=0,spacing3=5,undo=True,foreground="#183349")
        widget.grid(row=1,column=i,sticky="nsew",padx=(0,14 if i==0 else 0))
        return widget
    tpl=editor(0)
    result=editor(1)
    def fill(widget,text):
        widget.delete("1.0","end")
        widget.insert("1.0",text)
        widget.edit_modified(False)
    def default(event=None):
        if tpl.edit_modified() and not messagebox.askyesno("模板","用所选周期的内置模板替换当前模板？"):return
        fill(tpl,(ROOT/"templates"/(kind.get()+".md")).read_text(encoding="utf8"))
    default()
    selects[0].bind("<<ComboboxSelected>>",default)
    def save(widget):
        text=widget.get("1.0","end-1c")
        if not text.strip():return
        file=filedialog.asksaveasfilename(defaultextension=".md",filetypes=[("Markdown","*.md"),("文本","*.txt")])
        if file:
            try:Path(file).write_text(text,encoding="utf8")
            except OSError:status.set("文件保存失败，请换一个位置。")
    def load():
        path=filedialog.askopenfilename(filetypes=[("Markdown / 文本","*.md *.txt")])
        if path:
            try:
                fill(tpl,Path(path).read_text(encoding="utf-8-sig"))
                tpl.edit_modified(True)
            except (UnicodeError,OSError):status.set("无法读取，请选用 UTF-8 编码的 Markdown 或文本文件。")
    def copy():
        text=result.get("1.0","end-1c")
        if text.strip():
            root.clipboard_clear()
            root.clipboard_append(text)
            status.set("右侧内容已复制到剪贴板。")
    controls=[settings_btn]
    for i,buttons in enumerate([[("打开模板",load),("另存模板",lambda:save(tpl)),("恢复默认",default)],
                               [("复制内容",copy),("保存 Markdown",lambda:save(result))]]):
        row=ttk.Frame(panes)
        row.grid(row=2,column=i,sticky="w",pady=10)
        for label,fn in buttons:
            b=ttk.Button(row,text=label,command=fn)
            b.pack(side="left",padx=(0,6))
            controls.append(b)
    ttk.Label(root,textvariable=status,wraplength=780,foreground="#08675C").grid(row=3,column=0,sticky="w",padx=22,pady=4)
    ttk.Label(root,text="仅预览时数据留在本机。「采集并生成」将本次模板、仓库活动及邮件摘录发给 DeepSeek，可能产生 API 费用。",
              font=("Microsoft YaHei UI",9),foreground="#536C7F").grid(row=4,column=0,sticky="w",padx=22,pady=(2,16))
    worker=ThreadPoolExecutor(max_workers=1)
    def run(send):
        if send and not settings()["DEEPSEEK_API_KEY"]:
            status.set("请先填写 DeepSeek API Key。未调用模型。")
            config()
            return
        args=kind.get(),source.get(),tpl.get("1.0","end-1c")
        for b in controls+selects+[tpl]:b.configure(state="disabled")
        status.set("正在读取本周期记录"+("并生成报告…" if send else "…"))
        def job():
            bundle=collect(*args)
            data=bundle[0]
            if data["has_records"]!="yes":return "采集提示",data["empty"],data["info"]
            if send:
                out=generate(bundle)
                return args[0]+"  /  可编辑",out["report"],out["coverage"]
            lines=json.loads(data["prompt"])["素材（时间、渠道、事实）"]
            return "本机预览  /  本次未调用模型","\n\n".join("  ·  ".join(r) for r in lines),data["info"]
        future=worker.submit(job)
        def finish():
            if not future.done():
                root.after(120,finish)
                return
            for b in controls+[tpl]:b.configure(state="normal")
            for b in selects:b.configure(state="readonly")
            try:
                title,text,info=future.result()
                heading.set(title)
                fill(result,text)
                status.set(info)
            except ValueError as e:status.set("本次未生成 · "+str(e))
            except Exception as e:status.set("本次未生成，请核对本地配置。"+type(e).__name__)
        root.after(120,finish)
    for label,send in [("采集并生成",True),("仅预览",False)]:
        b=ttk.Button(toolbar,text=label,style="Go.TButton" if send else "TButton",command=lambda s=send:run(s))
        b.pack(side="right",padx=(8,0))
        controls.append(b)
    root.mainloop()

if __name__=="__main__":main()
