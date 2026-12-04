
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公告抓取脚本：江西/四川移动公告 + 江西/湖南/黑龙江联通公告

用法:
    python3 pipelines/scripts/announce_fetch.py --move-dir data --uni-dir unicom/data

说明:
    - 移动江西、四川公告列表/详情均采用静态 JSON GET。
    - 联通公告列表/详情共用 POST 接口，通过 province 参数区分省份。
    - 联通抓取江西(075)、湖南(074)、黑龙江(097)。
    - 每个省份最多保留最新 15 条公告。
"""

import os
import re
import json
import sys
import time
import datetime

# 源站(移动网关) TLS legacy renegotiation 兼容
_SSL_CNF = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "mobile", "openssl_legacy.cnf"
)

if os.path.exists(_SSL_CNF):
    os.environ.setdefault("OPENSSL_CONF", _SSL_CNF)

import urllib.request
import urllib.parse

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

MAX_KEEP = 15

# ---------------- 移动(江西、四川) ----------------

MOVE_SITE = "https://www.10086.cn"

MOVE_PROVINCES = {
    "江西": {
        "code": "jx",
        "channel": "791",
        "json_name": "5004505_873_2361",
    },
    "四川": {
        "code": "sc",
        "channel": "280",
        "json_name": "5004505_873_2361",
    },
}

# ---------------- 联通 ----------------

UNI_LIST_URL = (
    "https://www.10010.com/mall/service/query/announcementquery"
)

UNI_DETAIL_URL = (
    "https://www.10010.com/mall/service/query/announcementquerydetail"
)

# 联通各省公告代码
UNI_PROVINCES = {
    "江西": "075",
    "湖南": "074",
    "黑龙江": "097",
}

UNI_DETAIL_PAGE = (
    "https://www.10010.com/wt_links/index.html"
    "#/announcementDetail?announcementId={id}"
    "&pageSize=12&pageNo=1"
)

UNI_IMG_HOST = "https://m1.img.10010.com"

UNI_HDRS = {
    "User-Agent": UA,
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "Referer": "https://www.10010.com/wt_links/index.html",
    "Origin": "https://www.10010.com",
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

# 富文本中需要保留的基础标签
KEEP_TAGS = {
    "p", "br", "div", "span", "a", "img",
    "strong", "b", "em", "i", "u",
    "ul", "ol", "li", "table", "tr",
    "td", "th", "tbody", "thead",
    "h1", "h2", "h3", "h4", "blockquote"
}


def _http_get(url, headers=None, timeout=30):
    req = urllib.request.Request(
        url,
        headers=headers or {"User-Agent": UA}
    )

    return urllib.request.urlopen(
        req, timeout=timeout
    ).read().decode("utf-8", "ignore")


def _http_post(url, form, headers=None, timeout=30):
    data = urllib.parse.urlencode(form).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers=headers or {"User-Agent": UA}
    )

    return urllib.request.urlopen(
        req, timeout=timeout
    ).read().decode("utf-8", "ignore")


def strip_style(html):
    """清理富文本内联样式，保留基础排版属性"""

    def _fix(m):
        attrs = m.group(1)
        keep = []

        for kv in re.findall(
            r'([\w-]+)\s*:\s*([^;]+);?', attrs
        ):
            k = kv[0].strip().lower()
            v = kv[1].strip()

            if not k or not v:
                continue

            if k in (
                "color",
                "vertical-align",
                "text-align",
                "background-color"
            ):
                keep.append(f"{k}:{v}")

            elif v.startswith("#") and k.startswith("backg"):
                keep.append(f"{k}:{v}")

            elif k.startswith("background") and len(v) > 4:
                keep.append(f"{k}:{v}")

        return (
            ' style="' + ";".join(keep) + '"'
            if keep else ""
        )

    return re.sub(r'\sstyle="([^"]*)"', _fix, html)


def _safe_proto(url):
    """仅允许安全链接协议"""

    if not url:
        return ""

    u = str(url).strip()

    if u.startswith(("/", "#", "./", "../")):
        return u

    low = u.lower()

    for ok in ("http://", "https://", "mailto:"):
        if low.startswith(ok):
            return u

    return ""


def clean_html(raw):
    """清洗公告富文本"""

    if not raw:
        return ""

    h = raw

    h = re.sub(r"<\?xml.*?\?>", "", h, flags=re.S)

    h = re.sub(
        r"<style.*?</style>",
        "",
        h,
        flags=re.S | re.I
    )

    h = re.sub(
        r"<script.*?</script>",
        "",
        h,
        flags=re.S | re.I
    )

    h = re.sub(r"<!--.*?-->", "", h, flags=re.S)

    h = re.sub(
        r"<(?!/?(p|br|div|a|img|strong|b|em|i|u|ul|ol|li|table|tr|td|th|tbody|thead|h\d|blockquote)(\s|/|>))[^>]*>",
        "",
        h,
        flags=re.I
    )

    h = strip_style(h)

    h = re.sub(
        r'\s+(class|id|lang|dir|colspan|rowspan|border|width|height|align|cellpadding|cellspacing)="[^"]*"',
        "",
        h,
        flags=re.I
    )

    h = re.sub(
        r"\s+class=['\"][^'\"]*['\"]",
        "",
        h,
        flags=re.I
    )

    # 补全图片相对路径
    h = re.sub(
        r'(<img[^>]*?src=)["\'](?!https?://|data:)([^"\']*)["\']',
        lambda m: (
            m.group(1)
            + '"'
            + _abs_link(m.group(2), "move")
            + '"'
        ),
        h,
        flags=re.I
    )

    # 补全链接相对路径
    h = re.sub(
        r'(<a[^>]*?href=)["\'](?!https?://|#|mailto:)([^"\']*)["\']',
        lambda m: (
            m.group(1)
            + '"'
            + _abs_link(m.group(2), "move")
            + '"'
        ),
        h,
        flags=re.I
    )

    h = (
        h.replace("</p>", "</p>\n")
         .replace("<br>", "<br>\n")
         .replace("<br/>", "<br>\n")
         .replace("<br />", "<br>\n")
    )

    h = re.sub(r"\n{3,}", "\n\n", h)

    # 链接协议白名单
    h = re.sub(
        r'(<a[^>]*?href=)["\']([^"\']*)["\']',
        lambda m: (
            m.group(1)
            + '"'
            + _safe_proto(m.group(2))
            + '"'
        ),
        h,
        flags=re.I
    )

    h = re.sub(
        r'(<img[^>]*?src=)["\']([^"\']*)["\']',
        lambda m: (
            m.group(1)
            + '"'
            + _safe_proto(m.group(2))
            + '"'
        ),
        h,
        flags=re.I
    )

    return h.strip()


_img_dom = {
    "move": "https://www.10086.cn",
    "uni": UNI_IMG_HOST
}


def _abs_link(path, kind):
    if path.startswith(("http://", "https://", "data:")):
        return path

    if path.startswith("/"):
        if kind == "move":
            return MOVE_SITE + path

        return UNI_IMG_HOST + path

    return path


def html_to_text(h):
    """提取富文本纯文本，用于摘要"""

    t = re.sub(
        r"<br\s*/?>",
        "\n",
        h,
        flags=re.I
    )

    t = re.sub(
        r"</(p|div|tr|li|h\d)>",
        "\n",
        t,
        flags=re.I
    )

    t = re.sub(r"<[^>]+>", "", t)

    t = htmlmod_unescape(t)

    return re.sub(r"\s+", " ", t).strip()


def htmlmod_unescape(s):
    import html as _h
    return _h.unescape(s)


def find_attachments(content_html, site):
    """从正文中提取附件"""

    out = []

    for m in re.finditer(
        r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        content_html,
        flags=re.S | re.I
    ):
        href, name_raw = m.group(1), m.group(2)

        if (
            "/uploadBaseDir/" in href
            or re.search(
                r'\.(xlsx?|pdf|docx?|zip|rar|png|jpg|jpeg)(\?|$)',
                href,
                flags=re.I
            )
        ):
            name = (
                html_to_text(name_raw).strip()
                or os.path.basename(href.split("?")[0])
                or "附件"
            )

            link = (
                href
                if href.startswith("http")
                else site + href
            )

            if link not in [a["url"] for a in out]:
                out.append({
                    "name": name[:60],
                    "url": link
                })

    return out


def now_str():
    return datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))
    ).strftime("%Y-%m-%d %H:%M")


# ---------------- 移动抓取 ----------------

def fetch_move_province(province_name, config):
    """抓取指定省份的中国移动公告"""

    code = config["code"]
    channel = config["channel"]
    json_name = config["json_name"]

    base_url = (
        "https://www.10086.cn/aboutus/news/pannounce/"
        f"{code}/{channel}/"
    )

    list_url = base_url + json_name + ".json"

    detail_prefix = (
        base_url + json_name + "_detail_"
    )

    detail_page = (
        "https://www.10086.cn/aboutus/news/pannounce/"
        f"{code}/index_{channel}_{channel}_detail_"
        "{id}.html"
    )

    print(
        f"[移动-{province_name}] 拉取公告列表 ..."
    )

    raw = _http_get(list_url)
    j = json.loads(raw)

    lst = j.get("cData", {}).get("list") or []

    items = []

    for row in lst:
        href = row.get("detail_href") or ""

        m = re.search(
            r"_detail_(\d+)\.",
            href
        )

        if not m:
            continue

        mid = m.group(1)

        items.append({
            "id": mid,
            "title": row.get("noticeTitle") or "",
            "date": row.get("publishTime") or "",
            "page_url": detail_page.format(id=mid),
            "province": province_name,
        })

    items.sort(
        key=lambda x: x.get("date") or "",
        reverse=True
    )

    items = items[:MAX_KEEP]

    print(
        f"[移动-{province_name}] "
        f"列表 {len(lst)} 条，取最新 {len(items)} 条"
    )

    for it in items:
        try:
            dj = json.loads(
                _http_get(
                    detail_prefix + it["id"] + ".json"
                )
            )

            c = dj.get("cData", {}).get("content", {})

            text = c.get("text") or ""

            content = clean_html(text)

            it["summary"] = html_to_text(content)[:120]
            it["content"] = content

            it["attachments"] = find_attachments(
                content,
                MOVE_SITE
            )

        except Exception as e:
            print(
                f"[移动-{province_name}] "
                f"详情 {it['id']} 失败: {e}"
            )

            it["summary"] = ""
            it["content"] = ""
            it["attachments"] = []

        time.sleep(0.4)

    return items


def fetch_move():
    """抓取江西、四川移动公告并合并"""

    all_items = []

    for province_name, config in MOVE_PROVINCES.items():
        # 不吞掉省份列表请求异常，避免不完整数据覆盖旧文件
        province_items = fetch_move_province(
            province_name,
            config
        )

        all_items.extend(province_items)

    # 按省份 + 公告ID去重
    unique_items = {}

    for item in all_items:
        key = (
            item.get("province", ""),
            item.get("id", "")
        )

        unique_items[key] = item

    result = list(unique_items.values())

    result.sort(
        key=lambda x: x.get("date") or "",
        reverse=True
    )

    print(
        f"[移动] 江西、四川合并完成，"
        f"共 {len(result)} 条公告"
    )

    for province_name in MOVE_PROVINCES:
        count = sum(
            1 for x in result
            if x.get("province") == province_name
        )

        print(
            f"[移动] {province_name}: {count} 条"
        )

    return result


# ---------------- 联通抓取 ----------------

def fetch_uni(province_name, province_code):
    """抓取指定省份的联通公告"""

    print(
        f"[联通-{province_name}] 拉取公告列表 ..."
    )

    raw = _http_post(
        UNI_LIST_URL,
        {
            "pageNo": "1",
            "pageSize": str(MAX_KEEP + 5),
            "province": province_code,
            "condition": "0",
            "title": ""
        },
        UNI_HDRS
    )

    j = json.loads(raw)

    lst = j.get("result") or []

    items = []

    for row in lst:
        items.append({
            "id": row.get("id") or "",
            "title": row.get("title") or "",
            "date": (row.get("publishTime") or "")[:10],
            "page_url": UNI_DETAIL_PAGE.format(
                id=row.get("id") or ""
            ),
            "province": province_name,
            "province_code": province_code,
        })

    items = [
        x for x in items
        if x["id"]
    ]

    # 接口可能将置顶公告排在前面，因此按日期排序
    items.sort(
        key=lambda x: x.get("date") or "",
        reverse=True
    )

    items = items[:MAX_KEEP]

    print(
        f"[联通-{province_name}] "
        f"列表 {len(lst)} 条，取最新 {len(items)} 条"
    )

    for it in items:
        try:
            dj = json.loads(
                _http_post(
                    UNI_DETAIL_URL,
                    {
                        "announcementId": it["id"],
                        "pageSize": "12",
                        "pageNo": "1",
                        "province": province_code
                    },
                    UNI_HDRS
                )
            )

            n = dj.get("tNoticeDto") or {}

            text = n.get("noticeDetails") or ""

            content = clean_html(text)

            content = re.sub(
                r'(<img[^>]*?src=)["\'](?!https?://)([^"\']*)["\']',
                lambda m: (
                    m.group(1)
                    + '"'
                    + UNI_IMG_HOST
                    + m.group(2)
                    + '"'
                ),
                content,
                flags=re.I
            )

            it["title"] = n.get("title") or it["title"]

            it["date"] = (
                n.get("noticeTime") or it["date"]
            )[:10]

            it["summary"] = html_to_text(content)[:120]
            it["content"] = content

            it["attachments"] = find_attachments(
                content,
                UNI_IMG_HOST
            )

        except Exception as e:
            print(
                f"[联通-{province_name}] "
                f"详情 {it['id']} 失败: {e}"
            )

            it["summary"] = ""
            it["content"] = ""
            it["attachments"] = []

        time.sleep(0.4)

    # 按最终详情日期排序
    items.sort(
        key=lambda x: x.get("date") or "",
        reverse=True
    )

    return items


def fetch_all_uni():
    """抓取所有配置的联通省份并合并"""

    all_items = []

    for province_name, province_code in UNI_PROVINCES.items():
        province_items = fetch_uni(
            province_name,
            province_code
        )

        all_items.extend(province_items)

    # 按省份代码 + 公告ID去重
    unique_items = {}

    for item in all_items:
        key = (
            item.get("province_code", ""),
            item.get("id", "")
        )

        unique_items[key] = item

    result = list(unique_items.values())

    result.sort(
        key=lambda x: x.get("date") or "",
        reverse=True
    )

    print(
        f"[联通] 三省合并完成，共 {len(result)} 条公告"
    )

    for province_name, province_code in UNI_PROVINCES.items():
        count = sum(
            1 for x in result
            if x.get("province_code") == province_code
        )

        print(
            f"[联通] {province_name}({province_code}): "
            f"{count} 条"
        )

    return result


def write_json(items, path):
    data = {
        "updated": now_str(),
        "count": len(items),
        "items": items
    }

    os.makedirs(
        os.path.dirname(path),
        exist_ok=True
    )

    with open(
        path,
        "w",
        encoding="utf-8"
    ) as f:
        json.dump(
            data,
            f,
            ensure_ascii=False,
            indent=1
        )

    print(
        f"已写入 {path} ({len(items)} 条)"
    )


def _resolve(root, p):
    return (
        p
        if os.path.isabs(p)
        else os.path.join(root, p)
    )


def main():
    # 相对路径基准 = 仓库根目录
    root = os.path.dirname(
        os.path.dirname(
            os.path.dirname(
                os.path.abspath(__file__)
            )
        )
    )

    args = sys.argv[1:]

    move_dir = None
    uni_dir = None

    for i, a in enumerate(args):
        if a == "--move-dir" and i + 1 < len(args):
            move_dir = _resolve(
                root,
                args[i + 1]
            )

        if a == "--uni-dir" and i + 1 < len(args):
            uni_dir = _resolve(
                root,
                args[i + 1]
            )

    if move_dir:
        write_json(
            fetch_move(),
            os.path.join(move_dir, "announce.json")
        )

    if uni_dir:
        # 所有省份列表全部抓取成功后才写入文件
        # 避免某个省份请求失败时覆盖旧公告
        uni_items = fetch_all_uni()

        write_json(
            uni_items,
            os.path.join(uni_dir, "announce.json")
        )

    if not move_dir and not uni_dir:
        print(__doc__)


if __name__ == "__main__":
    main()
