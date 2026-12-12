"""人机验证识别层：纯正则判定，不依赖浏览器。

为什么单独一层：识别错了后面全错。把"这一页到底是什么挑战"做成**纯函数**，
才能在没有网络、没有浏览器、没有 key 的 CI 里被断言（见 tests/test_ksk_stealth.py）。

判定信号来自三处，缺一不可地互补：
- ``html``  —— 脚本标签、iframe 域名、响应内联变量（最可靠）
- ``final_url`` —— 挑战页跳转（如 ``/cdn-cgi/challenge-platform/...``）
- ``title`` —— 兜底（"Just a moment..."、"安全验证"）

覆盖率说明：本层只回答"是什么"，不回答"能不能过"。能否通过由 solvers 层与
站点风控强度共同决定，见 ``01_crawler/skills/web-scraping/09_stealth_stack.md``。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

# kind -> (中文名, 求解器家族)。family 决定交给哪个 provider 处理。
FAMILIES: dict[str, tuple[str, str]] = {
    "turnstile": ("Cloudflare Turnstile", "turnstile"),
    "cloudflare_challenge": ("Cloudflare 托管挑战（同源 JS 挑战）", "turnstile"),
    "recaptcha_v2": ("Google reCAPTCHA v2", "recaptcha"),
    "recaptcha_v3": ("Google reCAPTCHA v3（打分制）", "recaptcha"),
    "hcaptcha": ("hCaptcha", "hcaptcha"),
    "arkose": ("Arkose FunCaptcha", "arkose"),
    "geetest": ("极验 Geetest（滑块/点选）", "geetest"),
    "aws_waf": ("AWS WAF Captcha", "aws_waf"),
    "datadome": ("DataDome", "datadome"),
    "perimeterx": ("PerimeterX / HUMAN", "perimeterx"),
    "akamai": ("Akamai Bot Manager", "akamai"),
    "slider": ("通用滑块/点选", "slider"),
    "login_wall": ("登录墙", "none"),
}

# (kind, 权重, 正则)。同一 kind 命中越多权重累加，用于算 confidence。
SIGNATURES: tuple[tuple[str, float, str], ...] = (
    ("cloudflare_challenge", 0.55, r"<title>\s*just a moment", ),
    ("cloudflare_challenge", 0.35, r"cf-browser-verification|c__cf_chl|__cf_chl_opt|cf_chl_"),
    ("cloudflare_challenge", 0.30, r"/cdn-cgi/challenge-platform/"),
    ("turnstile", 0.55, r"cf-turnstile|class=\"cf-turnstile\""),
    ("turnstile", 0.35, r"challenges\.cloudflare\.com/(?:turnstile|cdn-cgi)"),
    ("recaptcha_v2", 0.55, r"class=\"[^\"]*g-recaptcha|g-recaptcha-response"),
    # 负向断言：v3 的页面同样加载 api.js（带 ?render=），不能把它算成 v2
    ("recaptcha_v2", 0.30, r"google\.com/recaptcha/api\.js(?!\?render=)"),
    ("recaptcha_v3", 0.50, r"recaptcha/api\.js\?render=|grecaptcha\.execute\("),
    ("hcaptcha", 0.55, r"class=\"[^\"]*h-captcha|h-captcha-response"),
    ("hcaptcha", 0.30, r"hcaptcha\.com/1/api\.js|js\.hcaptcha\.com"),
    ("arkose", 0.50, r"arkoselabs|funcaptcha|arkose_iframe"),
    ("geetest", 0.50, r"initGeetest|static\.geetest\.com|geetest\.js|gt\.js"),
    ("geetest", 0.25, r"\"gt\"\s*:\s*\"[0-9a-f]{20,}\""),
    ("aws_waf", 0.50, r"awswaf|captcha\.awswaf\.com|AwsWafIntegration"),
    ("datadome", 0.50, r"datadome|captcha-delivery\.com|geo\.captcha-delivery\.com"),
    ("perimeterx", 0.50, r"px-captcha|_pxAppId|perimeterx\.net|px-cloud\.net"),
    ("akamai", 0.45, r"_sec/cp_challenge|sec-if-cpt-container|akamai-bot-detector"),
    ("slider", 0.40, r"nc_1_wrapper|nc-container|sliderContainer|yidun_intelli|geetest_slider"),
    ("login_wall", 0.30, r"请先登录|请登录后|登录后继续|sign in to continue|login required"),
)

# 同一页可能同时命中多个 kind；数值越小越"挡路"，用于并列时选主挑战。
_PRECEDENCE = {
    "cloudflare_challenge": 0, "turnstile": 1, "datadome": 2, "perimeterx": 3,
    "akamai": 4, "aws_waf": 5, "recaptcha_v2": 6, "recaptcha_v3": 7,
    "hcaptcha": 8, "arkose": 9, "geetest": 10, "slider": 11, "login_wall": 12,
}

_SITEKEY_PATTERNS = (
    r'data-sitekey=["\']([^"\']{10,})["\']',
    r'data-site-key=["\']([^"\']{10,})["\']',
    r'sitekey["\']?\s*[:=]\s*["\']([^"\']{10,})["\']',
    r'websiteKey["\']?\s*[:=]\s*["\']([^"\']{10,})["\']',
    r'render=([0-9A-Za-z_\-]{20,})',
)


@dataclass
class Challenge:
    """一个被识别出的人机验证。"""

    kind: str
    confidence: float
    sitekey: str = ""
    family: str = ""
    evidence: list[str] = field(default_factory=list)
    title: str = ""
    url: str = ""

    @property
    def label(self) -> str:
        return FAMILIES.get(self.kind, (self.kind, "none"))[0]

    @property
    def supported(self) -> bool:
        """是否属于"可交给打码 API 求解"的类型（人工/点击型单独判定）。"""
        return self.family not in ("", "none", "datadome", "perimeterx", "akamai", "slider")

    def to_dict(self) -> dict:
        return {"kind": self.kind, "label": self.label, "family": self.family,
                "confidence": round(self.confidence, 2), "sitekey": self.sitekey,
                "evidence": self.evidence, "title": self.title,
                "url": strip_query(self.url), "supported": self.supported}


def strip_query(url: str) -> str:
    """账本/日志用：去掉 query 与 fragment，避免把 token 写进日志。"""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return ""
    if not parts.scheme:
        return (url or "").split("?")[0]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def extract_sitekey(html: str, kind: str = "") -> str:
    """从页面里抽 sitekey（打码 API 的必填入参）。抽不到返回空串。"""
    text = html or ""
    for pattern in _SITEKEY_PATTERNS:
        match = re.search(pattern, text, re.I)
        if match:
            value = match.group(1).strip()
            if value and value.lower() not in ("true", "false", "render"):
                return value
    if kind in ("geetest", "slider"):
        gt = re.search(r'"gt"\s*:\s*"([0-9a-zA-Z]{16,})"', text)
        if gt:
            return gt.group(1)
    return ""


def detect_all(html: str, *, url: str = "", title: str = "",
               final_url: str = "") -> list[Challenge]:
    """返回页面命中的全部挑战，按"挡路程度 + 置信度"排序。"""
    blob = "\n".join(x for x in (html or "", title or "", final_url or "") if x)
    if not blob.strip():
        return []
    scores: dict[str, float] = {}
    evidence: dict[str, list[str]] = {}
    for kind, weight, pattern in SIGNATURES:
        match = re.search(pattern, blob, re.I)
        if not match:
            continue
        scores[kind] = scores.get(kind, 0.0) + weight
        snippet = match.group(0)[:60]
        evidence.setdefault(kind, []).append(f"{pattern[:32]} → {snippet}")

    found: list[Challenge] = []
    for kind, score in scores.items():
        family = FAMILIES.get(kind, (kind, "none"))[1]
        found.append(Challenge(
            kind=kind,
            confidence=min(0.99, 0.45 + score / 2),
            sitekey=extract_sitekey(html, kind),
            family=family,
            evidence=evidence.get(kind, [])[:3],
            title=(title or "")[:120],
            url=final_url or url,
        ))
    found.sort(key=lambda c: (_PRECEDENCE.get(c.kind, 99), -c.confidence))
    return found


def detect(html: str, *, url: str = "", title: str = "", final_url: str = "") -> Challenge | None:
    """返回主挑战（没有则 None）。"""
    challenges = detect_all(html, url=url, title=title, final_url=final_url)
    return challenges[0] if challenges else None


def unsupported_reason(challenge: Challenge) -> str:
    """给"识别出来但过不去"的类型一句可执行的原因。"""
    if challenge.kind == "login_wall":
        return "登录墙不是人机验证：需要用户在浏览器里完成登录后复用 profile，脚本不代填凭据"
    if challenge.family in ("datadome", "perimeterx", "akamai"):
        return f"{challenge.label} 是设备指纹风控，不是独立验证码；只能靠引擎层指纹一致性 + 降频，打码 API 不适用"
    if challenge.family == "slider":
        return "滑块/点选需要视觉求解模型（如 GeekedTest），API 打码成功率波动大"
    return ""
