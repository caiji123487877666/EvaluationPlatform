"""门禁结果通知：发到一个群机器人 Webhook（飞书 / 钉钉 / 企业微信）或通用 JSON 接口。

NOTIFY_WEBHOOK_URL 为空时不发送。Webhook 地址里通常带令牌，日志里不打印地址。
发送失败只记日志，绝不影响门禁结论。
"""
import logging

import httpx

from app.config import get_settings
from app.models import Baseline, BaselineCheck, EvalTask

logger = logging.getLogger("eval-platform")


def _fmt(v: float) -> str:
    return f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):.3f}"


def _task_label(task: EvalTask) -> str:
    return task.name or f"任务 {task.id[:8]}"


def _link(path: str) -> str | None:
    base = get_settings().console_base_url.rstrip("/")
    return f"{base}{path}" if base else None


def _body(kind: str, text: str, data: dict) -> dict:
    if kind == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    if kind in ("dingtalk", "wecom"):
        return {"msgtype": "text", "text": {"content": text}}
    return {"text": text, **data}


async def send(text: str, data: dict) -> bool:
    s = get_settings()
    if not s.notify_webhook_url:
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(s.notify_webhook_url, json=_body(s.notify_webhook_kind, text, data))
        r.raise_for_status()
        # 飞书 / 钉钉 / 企业微信出错时也返回 HTTP 200，错误码在响应体里
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        code = body.get("code", body.get("errcode", 0)) if isinstance(body, dict) else 0
        if code not in (0, None):
            logger.warning("门禁通知被拒绝: code=%s msg=%s", code, body.get("msg") or body.get("errmsg"))
            return False
        return True
    except Exception as e:  # 通知失败不能影响门禁
        logger.warning("门禁通知发送失败: %s", type(e).__name__)
        return False


async def gate_result(task: EvalTask, bl: Baseline, check: BaselineCheck) -> bool:
    if check.passed and not get_settings().notify_on_pass:
        return False
    c = check.comparison
    title = "门禁通过" if check.passed else "门禁未通过：显著劣化"
    lines = [f"【{title}】{_task_label(task)} 对比基线「{bl.name}」",
             f"候选 − 基线：{_fmt(c['mean_diff'])}，95% 置信区间 [{_fmt(c['ci_low'])}, {_fmt(c['ci_high'])}]，"
             f"{c['n']} 个配对样本，劣化阈值 {check.effect_threshold}"]
    link = _link(f"/baselines/{bl.id}?check={check.id}")
    if link:
        lines.append(link)
    return await send("\n".join(lines), {
        "event": "gate_result", "pass": check.passed, "task_id": task.id, "baseline_id": bl.id,
        "check_id": check.id, "comparison": c, "effect_threshold": check.effect_threshold, "url": link})


async def gate_skipped(task: EvalTask, bl: Baseline | None, reason: str) -> bool:
    name = f"「{bl.name}」" if bl else ""
    lines = [f"【门禁未执行】{_task_label(task)} 没能与基线{name}比较：{reason}"]
    link = _link(f"/tasks/{task.id}")
    if link:
        lines.append(link)
    return await send("\n".join(lines), {
        "event": "gate_skipped", "task_id": task.id, "baseline_id": bl.id if bl else None,
        "reason": reason, "url": link})


async def task_event(task: EvalTask, event: str) -> bool:
    """任务失败或暂停（成本护栏、限流重试耗尽）：都需要人处理，默认就发。"""
    if not get_settings().notify_task_events:
        return False
    title = {"failed": "任务失败", "paused": "任务已暂停，需要处理"}[event]
    lines = [f"【{title}】{_task_label(task)}", task.error or "（没有错误信息）"]
    if event == "paused":
        lines.append("处理后在任务页点「恢复」，或执行 evalctl task resume")
    link = _link(f"/tasks/{task.id}")
    if link:
        lines.append(link)
    return await send("\n".join(lines), {
        "event": f"task_{event}", "task_id": task.id, "error": task.error, "url": link})
