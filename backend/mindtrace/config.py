"""全局配置：路径、阈值、版本号。

把阈值集中在此处的目的：
1. 报告中的每个判定阈值都能对应到一个具名常量，便于复现实验；
2. 单元测试可直接引用常量，避免测试与实现各写一份魔法数字。
"""
from __future__ import annotations

import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = APP_ROOT / "backend"
WEB_DIR = APP_ROOT / "web"

# 运行期数据（证据记录、学习档案、会话）默认落在项目 data/ 下。
# 通过环境变量可重定向，单元测试用临时目录隔离，避免污染真实证据。
DATA_DIR = Path(os.environ.get("MINDTRACE_DATA_DIR", str(APP_ROOT / "data")))
KB_PATH = Path(
    os.environ.get("MINDTRACE_KB_PATH", str(BACKEND_DIR / "knowledge" / "misconceptions.json"))
)

AGENT_VERSION = "1.0.0"
KB_SCHEMA_VERSION = "kb-1"

# ---- 输入护栏 ----
MAX_ANSWER_CHARS = int(os.environ.get("MINDTRACE_MAX_CHARS", "2000"))
MIN_ANSWER_CHARS = 4

# ---- 诊断判定 ----
TOP_K = 3                 # 每次检索返回的知识条目数
CONFIDENCE_THRESHOLD = 0.55   # 低于该置信度不直接下结论，改为追问
MARGIN_THRESHOLD = 0.12       # 第一名与第二名的最小差距，防止“边缘命中”
NONE_THRESHOLD = 0.30         # 低于该值判定为“未识别到明确错因”
BM25_WEIGHT = 0.50            # 检索得分权重
COVERAGE_WEIGHT = 0.50        # 证据词覆盖度权重
COVERAGE_SATURATION = 1.5     # 证据词覆盖度的饱和分母
MAX_EVIDENCE_SPANS = 4

# ---- Agent 循环 ----
MAX_AGENT_STEPS = 10
MAX_PROBE_ANSWER_CHARS = 1000

# ---- 服务 ----
HTTP_HOST = os.environ.get("MINDTRACE_HOST", "127.0.0.1")
HTTP_PORT = int(os.environ.get("MINDTRACE_PORT", "8765"))
MAX_BODY_BYTES = 64 * 1024
SESSION_TTL_SECONDS = 6 * 3600

# ---- 可选模型适配（默认关闭；未配置时不发起任何外部请求）----
LLM_ENABLED = os.environ.get("MINDTRACE_LLM_ENABLED", "0") == "1"
LLM_BASE_URL = os.environ.get("MINDTRACE_LLM_BASE_URL", "")
LLM_MODEL = os.environ.get("MINDTRACE_LLM_MODEL", "")
LLM_API_KEY = os.environ.get("MINDTRACE_LLM_API_KEY", "")
LLM_TIMEOUT_SECONDS = float(os.environ.get("MINDTRACE_LLM_TIMEOUT", "8"))
LLM_MAX_TOKENS = 256

# 证据与档案文件
EVIDENCE_FILE = "evidence.jsonl"
REVIEW_FILE = "reviews.jsonl"
PROFILE_DIR = "profiles"
SESSION_DIR = "sessions"
REQUEST_LOG = "requests.log"


def ensure_data_dirs(base: Path | None = None) -> Path:
    """创建运行期目录并返回数据根目录。"""
    root = Path(base) if base is not None else DATA_DIR
    (root / PROFILE_DIR).mkdir(parents=True, exist_ok=True)
    (root / SESSION_DIR).mkdir(parents=True, exist_ok=True)
    return root
