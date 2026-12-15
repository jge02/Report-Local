"""Private, read-only local report data collector. Python 3.11+."""
import base64
import imaplib
import os
import re
import ssl
import socket
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path


import httpx
CST = timezone(timedelta(hours=8))
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
POOL = ThreadPoolExecutor(max_workers=6)
imaplib.Commands.setdefault("ID", ("AUTH", "NONAUTH", "SELECTED"))


def window(period, now):
    end = now.astimezone(CST).replace(microsecond=0)
    start = end.replace(hour=0, minute=0, second=0)
    if period == "week":
        start -= timedelta(days=start.weekday())
    elif period == "month":
        start = start.replace(day=1)
    return start, end


def clean(s, size):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    s = re.sub(r"(?i)https?://\S+", "[链接]", s)
    s = re.sub(r"[\w.+-]+@[\w.-]+\.\w+", "[邮箱]", s)
    s = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机]", s)
    s = re.sub(r"(?i)\b(?:gh[pousr]_\w+|github_pat_\w+|sk-[\w-]{12,})", "[密钥]", s)
    s = re.sub(r"(?i)(验证码|动态码|密码|口令|password|otp|token|secret|api[_ -]?key)[\s:=：为]*\S+", r"\1[隐藏]", s)
    return s[:size]


def github(repo, start, end, deadline):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII) or any(x in (".","..") for x in repo.split("/")):
        return [], ["GitHub 仓库格式应为 owner/repo。"]
    user = os.getenv("GH_AUTHOR", "").strip()
    token = os.getenv("GH_TOKEN", "").strip()
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    rows, warnings = [], []
    stamp = lambda d: d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    with httpx.Client(headers=headers, timeout=9, trust_env=False) as client:
        for kind in ("commits", "issues"):
            opts = {"per_page": 100, "since": stamp(start-timedelta(seconds=1))}
            if kind == "commits":
                opts["until"] = stamp(end+timedelta(seconds=1))
                if user:
                    opts["author"] = user
                if os.getenv("GH_BRANCH"):
                    opts["sha"] = os.environ["GH_BRANCH"]
            else:
                opts.update(state="all", sort="updated", direction="desc")
                if user:
                    opts["creator"] = user
            try:
                for page in range(1, 6):
                    if time.monotonic() > deadline:
                        raise TimeoutError()
                    resp = client.get(f"https://api.github.com/repos/{repo}/{kind}", params=dict(opts,page=page))
                    resp.raise_for_status()
                    for item in resp.json():
                        if kind == "commits":
                            obj = item["commit"]
                            when = datetime.fromisoformat(obj["committer"]["date"])
                            title = clean(obj["message"].split("\n")[0], 180)
                            label = "提交 " + item["sha"][:8]
                            author = (item.get("author") or {}).get("login", "")
                        else:
                            when = datetime.fromisoformat(item["updated_at"])
                            title = clean(item["title"], 180)
                            author = (item.get("user") or {}).get("login", "")
                            pr = item.get("pull_request")
                            label = ("PR" if pr is not None else "Issue") + " #" + str(item["number"])
                            status = "已合并" if pr and pr.get("merged_at") else ("已关闭" if item["state"]=="closed" else "开放")
                            event = "新建" if datetime.fromisoformat(item["created_at"]) >= start else "有更新"
                            label += f" {event}，当前{status}"
                        if start <= when <= end:
                            rows.append(dict(time=when.astimezone(CST).isoformat(), source="GitHub",
                                        text=f"{repo} · {label} · {author or '作者未知'} · {title}"))
                    if "next" not in resp.links:
                        break
                else:
                    warnings.append(f"{repo} {kind} 达到 500 条上限。")
            except Exception as exc:
                code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
                warnings.append(f"{repo} {kind} 读取不完整（{code}），请检查权限、分支、网络及配额。")
    return rows, warnings


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden, self.chunks = 0, []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.hidden = max(0, self.hidden-1)

    def handle_data(self, data):
        if not self.hidden:
            self.chunks.append(data)


def mail_text(raw):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    title = clean(msg.get("Subject", "无主题"), 120)
    body = ""
    if os.getenv("MAIL_BODY", "1") == "1":
        part = msg.get_body(preferencelist=("plain","html"))
        if part and not part.get_filename():
            try:
                body = part.get_content()
            except (LookupError, UnicodeError):
                body = (part.get_payload(decode=True) or b"").decode("gb18030", "replace")
            if part.get_content_type() == "text/html":
                parser = VisibleText()
                parser.feed(body)
                body = "\n".join(parser.chunks)
            body = re.split(r"(?im)^\s*(?:>+|发件人[:：]|From:|On .+ wrote:|[- ]*Original Message|--\s*$)", body)[0]
    if re.search("验证码|动态密码|动态口令|重置密码|一次性密码|verification code|one.time pass|password reset|登录验证", title+" "+body, re.I):
        return None
    keywords = [x.strip().casefold() for x in os.getenv("MAIL_KEYWORDS","").split(",") if x.strip()]
    if keywords and not any(x in (title+" "+body).casefold() for x in keywords):
        return None
    return title + (" ｜ " + clean(body, 320) if body.strip() else "")


def mailbox(name):
    def enc(m):
        val = base64.b64encode(m.group().encode("utf-16be")).rstrip(b"=").replace(b"/",b",")
        return "&" + val.decode() + "-"
    name = re.sub(r"[^\x20-\x7e]+", enc, name.replace("&","&-"))
    return '"' + name.replace("\\","\\\\").replace('"','\\"') + '"'


def imap_date(d):
    return f"{d.day:02d}-{MONTHS[d.month-1]}-{d.year}"


def internal_date(line):
    m = imaplib.InternalDate.match(line)
    if not m:
        raise ValueError("INTERNALDATE")
    val = lambda k: int(m[k])
    minutes = (val("zoneh")*60+val("zonem")) * (-1 if m["zonen"] == b"-" else 1)
    dt = datetime(val("year"), MONTHS.index(m["mon"].decode())+1, val("day"),
                  val("hour"),val("min"),val("sec"),tzinfo=timezone(timedelta(minutes=minutes)))
    return dt.astimezone(CST)


def imap_ok(result):
    status, payload = result
    if status != "OK":
        raise RuntimeError("IMAP")
    return payload


def read_folder(conn, folder, label, start, end, deadline):
    imap_ok(conn.select(mailbox(folder), readonly=True))
    # Server calendar dates have no offset. Widen bounds, then compare exact instants.
    data = imap_ok(conn.uid("search", None, "SINCE", imap_date(start-timedelta(days=1)),
                            "BEFORE", imap_date(end+timedelta(days=2))))
    ids = (data[0] or b"").split()
    rows, warn, keep = [], [], {}
    if len(ids) > 1500:
        warn.append(f"{label}仅检查最新 1500 个候选。")
    ids = ids[-1500:]
    scanned=set()
    for offset in range(0,len(ids),100):
        if time.monotonic() >= deadline:
            raise TimeoutError()
        batch = ids[offset:offset+100]
        meta = imap_ok(conn.uid("fetch", b",".join(batch), "(UID INTERNALDATE)"))
        for line in meta:
            if not isinstance(line, bytes) or b"INTERNALDATE" not in line:
                continue
            uid = re.search(rb"\bUID (\d+)",line)[1]
            scanned.add(uid)
            when = internal_date(line)
            if start <= when <= end:
                keep[uid] = when
    if len(scanned)<len(ids):
        warn.append(f"{label}有部分邮件未返回到达时间。")
    if len(keep) > 150:
        warn.append(f"{label}有 {len(keep)} 封，仅解析最新 150 封。")
    chosen = sorted(keep, key=keep.get, reverse=True)[:150]
    failed = 0
    for offset in range(0,len(chosen),10):
        if time.monotonic() >= deadline:
            warn.append(f"{label}读取超时，部分邮件未处理。")
            break
        batch = chosen[offset:offset+10]
        spec = "BODY.PEEK[]<0.65536>" if os.getenv("MAIL_BODY","1")=="1" else "BODY.PEEK[HEADER.FIELDS (SUBJECT)]"
        items = imap_ok(conn.uid("fetch", b",".join(batch), f"(UID {spec})"))
        seen = set()
        for index,pair in enumerate(items):
            if not isinstance(pair,tuple):
                continue
            try:
                suffix = items[index+1] if index+1<len(items) and isinstance(items[index+1],bytes) else b""
                uid = re.search(rb"\bUID (\d+)",pair[0]+suffix)[1]
                if uid not in batch or uid in seen:
                    continue
                value = mail_text(pair[1])
                seen.add(uid)
                if value:
                    rows.append(dict(time=keep[uid].isoformat(), source="邮箱", text=label+" · "+value))
            except Exception:
                continue
        failed += len(batch)-len(seen)
    if failed:
        warn.append(f"{label}有 {failed} 封邮件未能解析。")
    return rows,warn


def mail(start,end,deadline):
    host = os.getenv("IMAP_HOST","").strip()
    if not all([host,os.getenv("IMAP_USER"),os.getenv("IMAP_PASSWORD")]):
        return [],["邮箱未配置，请检查 IMAP_HOST、IMAP_USER 和授权码。"]
    if host.lower()=="imap.qq.com" and not re.fullmatch("[A-Za-z]{16}",os.environ["IMAP_PASSWORD"]):
        return [],["QQ 邮箱授权码格式不符。请在 QQ 邮箱网页版 → 设置 → 账号与安全 → 安全设置 → IMAP/SMTP 服务生成 16 位字母授权码，填入 .env 的 IMAP_PASSWORD，保存后重新采集。请勿填写 QQ 密码。"]
    rows,warn = [],[]
    stage="连接"
    try:
        port=int(os.getenv("IMAP_PORT","993"))
        if not 0<port<65536:
            raise ValueError()
    except ValueError:
        return [],["IMAP_PORT 无效，QQ 邮箱请填写 993。"]
    try:
        with imaplib.IMAP4_SSL(host, port,
                               ssl_context=ssl.create_default_context(), timeout=12) as conn:
            stage="登录"
            conn.login(os.environ["IMAP_USER"],os.environ["IMAP_PASSWORD"])
            stage="读取"
            if "ID" in conn.capabilities or host.endswith((".163.com",".126.com")):
                try:
                    conn._simple_command("ID",'("name" "LocalReport" "version" "1.0" "vendor" "LocalReport")')
                except imaplib.IMAP4.error:
                    pass
            for folder, label in [(os.getenv("IMAP_FOLDER","INBOX"),"收到"),(os.getenv("IMAP_SENT",""),"已发")]:
                if not folder:
                    continue
                try:
                    chunk,notes = read_folder(conn,folder,label,start,end,deadline)
                    rows.extend(chunk)
                    warn.extend(notes)
                except Exception:
                    warn.append(f"邮箱「{label}」读取失败，请检查文件夹名、IMAP 权限和网络。")
            stage="退出"
    except socket.gaierror:
        warn.append("无法解析邮箱服务器域名，请检查 IMAP_HOST 和 DNS。")
    except ssl.SSLCertVerificationError:
        warn.append("邮箱服务器证书校验失败，请核对域名、系统时间和网络证书。")
    except ssl.SSLError:
        warn.append("邮箱 TLS 握手失败，请检查 IMAP TLS 端口和网络。")
    except TimeoutError:
        warn.append(f"邮箱{stage}超时，请检查网络能否访问 IMAP 端口 {port}。")
    except imaplib.IMAP4.abort:
        warn.append(f"邮箱{stage}时连接中断，请检查网络并稍后重试。")
    except imaplib.IMAP4.error:
        warn.append("邮箱拒绝登录，请检查 IMAP 开关、账号与客户端授权码。" if stage=="登录" else f"邮箱{stage}时出现 IMAP 协议错误。")
    except Exception as exc:
        warn.append(f"邮箱{stage}失败（{type(exc).__name__}），请检查服务地址和网络。")
    return rows,warn


def collect(period,source,now):
    start,end = window(period,now)
    deadline = time.monotonic()+40
    jobs,notes,rows = {},[],[]
    if source in ("github","both"):
        repos = list(dict.fromkeys(s.strip() for s in os.getenv("GH_REPOS","").split(",") if s.strip()))
        if not repos:
            notes.append("GitHub 未配置 GH_REPOS。")
        if len(repos)>5:
            notes.append("仅采集前 5 个仓库。")
        for repo in repos[:5]:
            jobs[POOL.submit(github,repo,start,end,deadline)] = repo
    if source in ("mail","both"):
        jobs[POOL.submit(mail,start,end,deadline)] = "邮箱"
    done,_ = wait(jobs, timeout=45)
    for job,name in jobs.items():
        if job not in done or job.exception():
            job.cancel()
            notes.append(name+" 超时或读取失败。")
        else:
            chunk,warn = job.result()
            rows.extend(chunk)
            notes.extend(warn)
    rows.sort(key=lambda r:r["time"],reverse=True)
    unique = {(r["source"],r["time"],r["text"]):r for r in rows}
    picked = []
    # Reserve space for each source in the model context.
    for label in ("GitHub","邮箱"):
        group = [r for r in unique.values() if r["source"]==label]
        limit = 50 if source=="both" else 90
        if len(group)>limit:
            notes.append(f"{label} 有 {len(group)} 条，仅提供最新 {limit} 条。")
        picked.extend(group[:limit])
    return dict(start=start.isoformat(),end=end.isoformat(),rows=sorted(picked,key=lambda r:r["time"]),warnings=notes)


