"""Shadow strategy mail rendering and isolated delivery state."""
import hashlib
import html
import math
import os
import sqlite3
import time
from email.message import EmailMessage
from email.utils import getaddresses
from pathlib import Path

from engine_core import report_mailer
from .engine import spec_by_name
from .unified_portfolio import ROUTER_PORTFOLIO_NAMES

RECIPIENT = '412826313@qq.com'
NAMES = ('main_a_p2', 'main_a_p2_lu_hold', 'baseline_pos20')
_ROUTER_LABEL_ZH = {'ROUTER_ACTIVE': '路由已建仓', 'ROUTER_CASH_GATE': '弱流抽血空仓', 'ROUTER_IDLE': '无信号观望', 'ROUTER_DRAIN': '只卖不买清仓'}
_INERTIA_LABEL_ZH = {'ROTATION_INERTIA': '温和轮动', 'RETREAT_INERTIA': '防守退潮', 'MAIN_UP_INERTIA': '主升惯性'}

STRATEGY_DISPLAY_NAMES = {
    'tld_auction_lift': '屠龙刀水上竞价反核(池≤30+创伤记忆)',
    'cyb_20cm_space_1b': '创业板20cm首板破局(09:25买)',
    'lkl_space_dragon': '龙空龙·换代真龙(09:25买)',
    'lkl_first_break_rebound': '龙空龙·高标首断反核(09:25买)',
    'router_v1_0_toolbox': '工具箱路由无惯性版',
    'router_v1_1_inertia': '工具箱惯性路由防守版',
    'router_v2_0_sharp': '精锐锋利总控路由',
    'egc45_expectation_gap': '题材预期差容量双模(09:45买)',
    'egc45_evo_gated': '题材预期差演化门控对照(09:45买)',
    'tfd45_trend_dip': '趋势分歧低吸(09:45买)',
    'unified_ab50_dtcool0': '三柱统一组合(双轨50%+dt冷却)',
    'theme_peer_relay_0925': '竞价同伴共振接力',
    'theme_funnel_1b2b_0925': '漏斗首板二板多因子',
    'solo_vol3x_lift35': '新独秀放量(09:35买)',
    'c6_ice_low_vol_45': '极冰企稳(09:45买)',
    'b1_low_pos20': '牛市低位板块(09:45买)',
    'b1_dual_green': '牛熊双模快打(09:45买)',
    'baseline_low_pos20': '无门控低位对照(09:45买)',
    'r2_b1_ice25_s6': '牛市+极冰抄底(09:45买)',
    'c6_300_ice_pos20_top5': '冰点20cm大跌抄底(09:30买)',
    'dt_s3_seat_follow': '龙虎榜优质席位跟随(09:30买)',
    'v1_h3_cont_2m': '高位竞价开盘2分续强(09:32买)',
    'sym_3b_res_auc_pos': '3B龙头共生首板高开(09:30买)',
    'sym_succ_auc_pos': '题材身位继承与卡位共振(09:30买)',
    'solo_shd_break_pos': '主板独秀上影突破(09:30买)',
    'sym_vol_clean_res': '3B龙头缩量首板共振(09:30买)',
}


_SHORT_NAMES = {
    'tld_auction_lift': '屠龙刀竞价',
    'cyb_20cm_space_1b': '创业板首板破局',
    'lkl_space_dragon': '换代真龙',
    'lkl_first_break_rebound': '首断反核',
    'router_v1_0_toolbox': '路由无惯性',
    'router_v1_1_inertia': '惯性路由',
    'router_v2_0_sharp': '锋利路由',
    'egc45_expectation_gap': '预期差容量',
    'egc45_evo_gated': '预期差演化门控',
    'tfd45_trend_dip': '强趋势分歧',
    'unified_ab50_dtcool0': '统一组合',
    'theme_peer_relay_0925': '竞价同伴共振接力',
    'theme_funnel_1b2b_0925': '漏斗首板二板多因子',
    'solo_vol3x_lift35': '新独秀35',
    'c6_ice_low_vol_45': '极冰企稳',
    'c6_300_ice_pos20_top5': '冰点', 'dt_s3_seat_follow': '龙虎榜',
    'v1_h3_cont_2m': 'V1', 'sym_3b_res_auc_pos': '3B共生',
    'sym_succ_auc_pos': '身位卡位', 'solo_shd_break_pos': '独秀突破',
    'sym_vol_clean_res': '3B缩量', 'b1_low_pos20': '牛市低位',
    'b1_dual_green': '双模绿灯', 'r2_b1_ice25_s6': '极冰抄底',
    'baseline_low_pos20': '无门控', 'main_a_p2': '主线A2',
    'main_a_p2_lu_hold': '主线A2锁', 'baseline_pos20': '基线20',
}


def _alert(payload):
    count = payload.get('sev_pos_trigger_count')
    return payload.get('high_board_crowd_alert') is True or (isinstance(count, (int, float)) and count > 0)


def _warning_text(payload):
    count = payload.get('sev_pos_trigger_count')
    return f"⚠️ 刹车片 · 偏离撞线 {count if count is not None else '未知'}家（本地测算）"


def _pick_names_summary(picks, limit=2):
    names = list(dict.fromkeys(p.get('name') or p['symbol'] for p in picks))
    summary = '/'.join(names[:limit])
    return f'{summary}等{len(names)}只' if len(names) > limit else summary


def _unique_picks(picks):
    result = {}
    for pick in picks:
        result.setdefault(pick['symbol'], pick)
    return list(result.values())


def _subject(subject, payload, prefix=None):
    count = payload.get('active_monitoring_count')
    if isinstance(count, (int, float)) and count > 0:
        subject += f' · 监管{int(count)}家'
    return f'{prefix} {subject}' if prefix else subject


def _pick_view(picks):
    return f'买点{len(picks)}只({_pick_names_summary(picks)})' if picks else '无买点观望'


def _ice_gate(payload):
    state = payload.get('is_ice')
    status = '已激活 (<=25°)' if state is True else '未触发 (非冰点)' if state is False else '未知'
    return f'冰点门控: {status}（昨收温度参考 {_num(payload.get("prev_eod_temp"), "°", digits=1)}）'


def _display_name(name):
    spec = spec_by_name().get(name)
    cn = (spec.display_name if spec else None) or STRATEGY_DISPLAY_NAMES.get(name)
    return cn if name in ROUTER_PORTFOLIO_NAMES else f'{cn} [{name}]' if cn else name


def _short_name(name):
    spec = spec_by_name().get(name)
    return (spec.short_name if spec else None) or _SHORT_NAMES.get(name, name)


def _sell_time_label(name):
    spec = spec_by_name().get(name)
    return spec.sell_time_label if spec else None


def _message(subject, lines, recipients, markup):
    addresses = list(recipients)
    if not addresses or any(a.strip().lower() != RECIPIENT for a in addresses):
        raise ValueError('shadow email recipient policy rejected message')
    msg = EmailMessage()
    msg['To'] = ', '.join(addresses)
    msg['Subject'] = subject
    body = '\n'.join(lines)
    msg.set_content(body)
    msg.add_alternative(markup, subtype='html')
    msg['X-Core-Report-SHA256'] = hashlib.sha256((subject + '\n' + body).encode()).hexdigest()
    return msg


def _by_name(records):
    if isinstance(records, dict):
        return records
    return {record['strategy']: record for record in records}


def _esc(value):
    return html.escape(str(value), quote=True)


def _num(value, suffix='', signed=False, digits=2):
    if not isinstance(value, (int, float)):
        return '未知'
    return f"{value:+.{digits}f}{suffix}" if signed else f"{value:.{digits}f}{suffix}"


def _color(value):
    return '#DC2626' if isinstance(value, (int, float)) and value > 0 else '#059669' if isinstance(value, (int, float)) and value < 0 else '#475569'


def _wan(value):
    if not isinstance(value, (int, float)):
        return '未知'
    return f'{value/10000:.2f}万'


def _positions(positions, names=None):
    names = names or {}
    if not positions:
        return '空仓'
    return '；'.join(f"{p['symbol']}{names.get(p['symbol'], '')}({p['qty']*p['cost_basis']/10000:.1f}万@{p['cost_basis']:.2f})" for p in positions)


def _card(content):
    return f'<div style="background:#f9fafb;border:1px solid #e5e7eb;border-radius:10px;padding:12px;margin:8px 0;font-size:15px;overflow-wrap:anywhere">{content}</div>'


_MONO = 'ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace'


def _mono(value, extra_style=''):
    return f'<span style="font-family:{_MONO};font-variant-numeric:tabular-nums;{extra_style}">{_esc(value)}</span>'


def _badge(value, tone='neutral'):
    colors = {
        'neutral': 'background:#F1F5F9;color:#334155;border:1px solid #E2E8F0',
        'unified': 'background:#EFF6FF;color:#1D4ED8;border:1px solid #BFDBFE',
        'buy': 'background:#FEF2F2;color:#DC2626;border:1px solid #FECACA',
        'warn': 'background:#FFFBEB;color:#B45309;border:1px solid #FDE68A',
        'green': 'background:#ECFDF5;color:#047857;border:1px solid #A7F3D0',
    }
    return f'<span style="display:inline-block;border-radius:999px;padding:2px 8px;font-size:12px;font-weight:600;line-height:1.35;white-space:nowrap;{colors[tone]}">{_esc(value)}</span>'


def _table(headers, rows):
    # Existing callers supply already escaped HTML cells.
    return '<table role="presentation" style="width:100%;table-layout:fixed"><tbody>' + ''.join('<tr><td>' + _card('<br>'.join(f'<span style="color:#4b5563">{_esc(h)}：</span>{cell}' for h, cell in zip(headers, row))) + '</td></tr>' for row in rows) + '</tbody></table>'


def _section(title, content):
    return f'<div style="padding:12px 0 0;margin-top:10px;border-top:1px solid #E2E8F0"><div style="font-size:15px;font-weight:700;color:#111827;margin:0 0 8px"><span style="display:inline-block;width:3px;height:12px;background:#1D4ED8;margin-right:7px"></span>{_esc(title)}</div>{content}</div>'


def _page(content):
    return '<!doctype html><html><body style="margin:0;background:#f3f4f6;color:#1f2937;font-family:sans-serif;font-size:15px;line-height:1.55"><div style="max-width:600px;margin:0 auto;padding:12px"><div style="background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:16px">' + content + '</div></div></body></html>'


def _named_symbols(payload, key):
    names = payload.get('symbol_names') or {}
    return ', '.join(f"{s} {names.get(s, '')}".strip() for s in (payload.get(key) or []))



def _compact_page(content):
    return ('<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<style>@media only screen and (max-width:480px){.compact-col{width:100% !important;flex-basis:100% !important}.kpi-cell{flex-basis:46% !important;width:46% !important}}</style></head>'
            '<body style="margin:0;background:#EEF2F6;color:#0F172A;font-family:-apple-system,BlinkMacSystemFont,&quot;PingFang SC&quot;,&quot;Hiragino Sans GB&quot;,&quot;Microsoft YaHei&quot;,&quot;Helvetica Neue&quot;,Arial,sans-serif;font-size:15px;line-height:1.45">'
            '<div style="max-width:600px;margin:0 auto;padding:10px 8px"><div style="background:#FFFFFF;border:1px solid #CBD5E1;border-radius:10px;overflow:hidden">'
            + content + '</div></div></div></body></html>')


def _compact_header(clock, trade_date, count, extra='', accent=None, count_label=None):
    result = count_label or (f'触发{count}只' if count else '无买点')
    accent = accent or ('#1D4ED8' if clock == '18:10' else '#DC2626' if count else '#475569')
    return (f'<div class="meta-row" style="background:#0F172A;color:#FFFFFF;padding:13px 16px;border-top:3px solid {accent}">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:4px"><strong style="font-size:16px">{_esc(clock)} · {_esc(trade_date[5:])}</strong>'
            f'<strong style="background:{"#DC2626" if count and not count_label else "#334155"};color:#FFFFFF;border-radius:12px;padding:2px 8px">{_esc(result)}</strong></div>'
            f'<div style="color:#CBD5E1;font-size:13px;margin-top:4px">{_esc(extra)}</div></div><div style="padding:14px 14px 12px">')


def _compact_card(content, accent='#DC2626', cooled=False):
    style = 'background:#F8FAFC;border:1px dashed #CBD5E1;color:#64748B' if cooled else f'background:#FFFFFF;border:1px solid #E2E8F0;border-left:3px solid {accent}'
    return f'<div style="{style};border-radius:8px;padding:8px 10px;margin:0 0 8px;font-size:15px">{content}</div>'


def _signal_card(title, badges, metrics, instruction, accent='#DC2626', cooled=False):
    style = 'background:#F8FAFC;border:1px dashed #CBD5E1' if cooled else f'background:#FFFFFF;border:1px solid #E2E8F0;border-left:3px solid {accent}'
    title_color = '#64748B' if cooled else '#0F172A'
    metrics_color = '#64748B' if cooled else '#334155'
    strip = '#F1F5F9' if cooled else '#F8FAFC'
    return (f'<div style="{style};border-radius:8px;overflow:hidden;margin:0 0 8px">'
            f'<div style="padding:9px 12px 5px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px"><strong style="font-size:16px;color:{title_color}">{_esc(title)}</strong><div>{badges}</div></div>'
            f'<div style="padding:0 12px 8px;font-size:13.5px;color:{metrics_color};line-height:1.5">{metrics}</div>'
            f'<div style="background:{strip};border-top:1px solid #E2E8F0;padding:6px 12px;font-size:12.5px;color:#475569;line-height:1.45">{_esc(instruction)}</div></div>')


def _ledger(content, highlight=False):
    style = 'background:#EFF6FF;border-left:4px solid #1D4ED8;padding:10px' if highlight else 'padding:10px 4px'
    return f'<div style="{style};border-bottom:1px solid #E2E8F0">{content}</div>'


def _footer(content):
    return f'<div style="margin-top:12px;padding-top:8px;border-top:1px solid #E2E8F0;color:#64748B;font-size:12px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:4px">{content}</div>'


def _eod_row(name, mark, deriv, positions):
    ret = (mark['nav'] - 1) * 100
    nav = _num(mark.get('nav'), digits=4)
    mdd = _num(mark['max_drawdown'] * 100, '%') if isinstance(mark.get('max_drawdown'), (int, float)) else '未知'
    cash = _wan(mark.get('cash'))
    equity = mark.get('equity')
    cash_raw = mark.get('cash')
    value = _wan(equity - cash_raw) if isinstance(equity, (int, float)) and isinstance(cash_raw, (int, float)) else '未知'
    exposure = (equity - cash_raw) / equity * 100 if isinstance(equity, (int, float)) and equity > 0 and isinstance(cash_raw, (int, float)) else None
    exposure_html = f'<strong style="font-size:18px;color:#DC2626">仓位 {_esc(_num(exposure, "%", digits=1))}</strong>' if mark.get('positions') else ''
    if name == 'unified_ab50_dtcool0':
        cells = ''.join(f'<div style="flex:1 1 28%;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:6px;padding:6px 8px"><div style="font-size:11px;color:#64748B">{label}</div><strong style="font-size:14px">{_mono(val)}</strong></div>' for label, val in (('最大回撤 MDD%', mdd), ('可用现金', cash), ('持仓市值', value)))
        return (f'<div style="background:#FFFFFF;border:1px solid #BFDBFE;border-left:4px solid #1D4ED8;border-radius:8px;overflow:hidden;margin:0 0 12px"><div style="background:#EFF6FF;padding:10px 12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px"><div><strong style="font-size:16px">统一组合</strong> {_badge("NAV " + nav, "unified")} {exposure_html}</div>{_mono(_num(ret, "%", True), f"font-size:22px;font-weight:700;color:{_color(ret)}")}</div><div style="display:flex;flex-wrap:wrap;gap:6px;padding:10px 12px;border-bottom:1px solid #F1F5F9">{cells}</div><div style="padding:8px 12px;font-size:13px;color:#334155;line-height:1.55">推导：{_esc(deriv)}<br>持仓：{_esc(positions)}</div></div>')
    return _ledger(f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px"><div><strong>{_esc(_short_name(name))}</strong> {_badge("NAV " + nav)} {exposure_html}</div>{_mono(_num(ret, "%", True), f"font-weight:700;color:{_color(ret)}")}</div><div style="font-size:13px;color:#475569">推导：{_esc(deriv)}<br>最大回撤 MDD% {_mono(mdd)} ｜ 现金 {_mono(cash)} ｜ 持仓市值 {_mono(value)} ｜ 持仓：{_esc(positions)}</div>', highlight=name == 'router_v2_0_sharp')


def _kpis(items):
    return '<div style="display:flex;flex-wrap:wrap;gap:4px">' + ''.join(
        f'<div class="kpi-cell" style="box-sizing:border-box;flex:1 1 23%;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:6px;padding:7px 9px"><div style="font-size:11px;color:#64748B">{_esc(label)}</div><strong style="font-size:15px;color:{color};font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-variant-numeric:tabular-nums">{_esc(value)}</strong></div>' for label, value, color in items) + '</div>'


def _empty_picks():
    return '<div style="border:1px dashed #CBD5E1;border-radius:6px;padding:10px;margin:6px 8px;color:#64748B;text-align:center">无买点 ｜ 策略未触发</div>'


def _brake_labels(payload):
    names = payload.get('symbol_names') or {}
    times = payload.get('sev_pos_trigger_times') or {}
    return [' '.join(str(v) for v in (symbol, names.get(symbol), times.get(symbol)) if v)
            for symbol in payload.get('sev_pos_trigger_symbols') or []]


def _risk_lines(payload):
    names = payload.get('symbol_names') or {}
    windows = payload.get('monitoring_windows') or {}
    lines = []
    count = payload.get('active_monitoring_count')
    if isinstance(count, (int, float)) and count > 0:
        lines.append(f'🏛️ 真监管 · 重点监控 {count}只')
        lines.extend(' '.join(str(v) for v in (s, names.get(s), windows.get(s)) if v) for s in payload.get('active_monitoring_symbols') or [])
    if _alert(payload):
        lines.extend([_warning_text(payload), *_brake_labels(payload)])
    rooms = payload.get('near_severe_rooms') or {}
    near = [f"{s}{' '+str(names[s]) if names.get(s) else ''}(余{_num(rooms.get(s), '%', True, 1)})" for s in payload.get('near_severe_symbols') or []]
    if near:
        lines.append('临近冲线: ' + '、'.join(near))
    return lines


def _compact_warning(payload, warning=None):
    names = payload.get('symbol_names') or {}
    windows = payload.get('monitoring_windows') or {}
    count = payload.get('active_monitoring_count')
    blocks = []
    def pills(labels):
        return ' '.join(f'<span style="display:inline-block;background:#fff;border-radius:10px;padding:1px 6px;margin:2px">{_esc(label)}</span>' for label in labels)
    if isinstance(count, (int, float)) and count > 0:
        labels = [' '.join(str(v) for v in (s, names.get(s), windows.get(s)) if v) for s in payload.get('active_monitoring_symbols') or []]
        blocks.append(f'<div class="core-block" style="background:#FFF1F2;color:#9F1239;border:1px solid #FECDD3;border-radius:6px;padding:6px">🏛️ 真监管 · 重点监控 {_esc(count)}只<br>{pills(labels)}</div>')
    if _alert(payload) or payload.get('near_severe_symbols'):
        title = _warning_text(payload) if _alert(payload) else '⚠️ 本地偏离风险'
        rooms = payload.get('near_severe_rooms') or {}
        near = [f"{s}{' '+str(names[s]) if names.get(s) else ''}(余{_num(rooms.get(s), '%', True, 1)})" for s in payload.get('near_severe_symbols') or []]
        blocks.append(f'<div class="core-block" style="background:#FFFBEB;color:#92400E;border:1px solid #FDE68A;border-radius:6px;padding:6px">{_esc(title)}<br>{pills(_brake_labels(payload))}' + (f'<div>{_esc("临近冲线: " + "、".join(near))}</div>' if near else '') + '</div>')
    return ''.join(blocks)

def _single_scan(name, picks):
    status = 'buy' if picks else 'empty'
    return f'<div>策略扫描状态</div><div class="strategy-grid" style="display:flex;flex-wrap:wrap;gap:4px"><div class="compact-col" style="width:48%">{_esc(name)} {_badge(status, 'buy' if status == 'buy' else 'neutral')}</div></div>'


def build_c6_preopen_email(trade_date, payload, *, recipients, subject_prefix=None):
    picks = payload['candidates']
    subject = _subject('【09:30 冰点策略】' + _pick_view(picks), payload, subject_prefix)
    instruction = '09:30:05 卖一挂单等权买入（50%资金袖），次日 09:45 卖一退出；若一字涨停买不到直接放弃、不替补'
    cards = []
    show_ice = payload.get('show_ice_gate', True)
    lines = [subject] + ([_ice_gate(payload)] if show_ice else [])
    lines.extend(_risk_lines(payload))
    for p in picks:
        detail = (f"pos20 {_num(p.get('pos20_prev'))} | 昨跌% {_num(p.get('prev_pct_chg'), signed=True)} | "
                  f"09:25价 {_num(p.get('price25'))} / 涨幅 {_num(p.get('p25'), '%', True)} / 竞价额 {_wan(p.get('amt25_yuan'))}")
        name = f"{p['symbol']} {p.get('name') or '未知'}"
        lines.extend([name + ' ' + detail, instruction])
        cards.append(_signal_card(name, _badge('冰点', 'buy'), f'pos20 {_mono(_num(p.get("pos20_prev")))} | 昨跌% {_mono(_num(p.get("prev_pct_chg"), signed=True))} | 09:25价 {_mono(_num(p.get("price25")))} / 涨幅 {_mono(_num(p.get("p25"), "%", True), f"color:{_color(p.get('p25'))}")} / 竞价额 {_mono(_wan(p.get("amt25_yuan")))}', '买入原因：冰点低位；' + instruction))
    body = _compact_header('09:26', trade_date, len(picks), _ice_gate(payload))
    body += _compact_warning(payload)
    return _message(subject, lines, recipients, _compact_page(body + (''.join(cards) or _empty_picks()) + _single_scan('冰点', picks)))


def build_auction_preopen_email(trade_date, payload, *, recipients, subject_prefix=None):
    total = payload.get('total_picks', 0)
    temp = payload.get('prev_eod_temp')
    unified_only = bool(payload.get('unified_only_mail'))
    strategies = [s for s in payload.get('strategies') or [] if (s.get('unified_pillar') if unified_only else s.get('email_enabled', True))]
    groups = [(s['name'], s.get('picks') or []) for s in strategies]
    active = [(name, picks) for name, picks in groups if picks]
    all_picks = _unique_picks([p for _, picks in active for p in picks])
    detail = _pick_view(all_picks)
    if unified_only:
        detail = '统一组合 · ' + detail
    elif len(active) == 1:
        detail = _short_name(active[0][0]) + _pick_view(_unique_picks(active[0][1]))
    subject = _subject('【09:26 竞价策略】' + detail, payload, subject_prefix)
    warning = _warning_text(payload) if _alert(payload) else None
    show_ice = payload.get('show_ice_gate', True)
    lines = [subject] + ([_ice_gate(payload)] if show_ice else [])
    lines.extend(_risk_lines(payload))
    unified = payload.get('unified_preopen') or {}
    pct = lambda key, default: f"{unified.get(key, default) * 100:g}%"
    active_pillars = unified.get('active_pillars')
    banner = f"统一组合仓控：早盘≤{pct('morning_cap', .5)} ｜ 单票≤{pct('single_stock_cap', .2)}"
    if active_pillars is None or 'b1_dual_green' in active_pillars:
        banner += f" ｜ 熊市绿灯{pct('b1_bear_green_cap', .5)}/牛市{pct('b1_bull_cap', 1)}"
    cooldown = '⚠️ 统一组合触发 dt_s3 连日冷却：今日 09:30 跳过龙虎榜信号'
    unified_html = ''
    if unified.get('enabled'):
        lines.append(banner)
        unified_html = f'<div style="padding:8px 10px;background:#EFF6FF;border:1px solid #BFDBFE;border-radius:6px;color:#1E3A8A;font-size:13px">{_esc(banner)}</div>'
        if unified.get('dt_cooled_today') and (not strategies or any(s['name'] == 'dt_s3_seat_follow' for s in strategies)):
            lines.append(cooldown)
            unified_html += f'<div style="padding:6px;color:#b91c1c;font-weight:bold;background:#fef2f2">{_esc(cooldown)}</div>'
    cards, scans = [], []
    for strategy in strategies:
        cname = _display_name(strategy['name'])
        reason = strategy.get('reason') or '未知'
        short_name = f"统一组合·{_short_name(strategy['name'])}" if unified_only else _display_name(strategy['name']).split('(')[0].split(' [')[0]
        if unified_only:
            cname = short_name
        cooled_pick = bool(unified.get('enabled') and unified.get('dt_cooled_today') and strategy['name'] == 'dt_s3_seat_follow')
        cool_label = _badge('冷却跳过', 'warn') if cooled_pick else ''
        status = strategy.get('status', '未知')
        scan_badge = cool_label if cooled_pick else _badge(status, 'buy' if status == 'buy' else 'neutral')
        scans.append(f'<div class="compact-col" style="box-sizing:border-box;flex:1 1 48%;width:48%;padding:3px 5px;background:#f8fafc;border:1px solid #e5e7eb;border-radius:5px"><strong>{_esc(short_name)}</strong> {scan_badge}</div>')
        lines.append(f'{cname} | {strategy.get("status", "")} | {reason}')
        for p in strategy.get('picks') or []:
            name = f"{p['symbol']} {p.get('name') or '未知'}"
            detail = f"09:25价 {_num(p.get('price25'))} / 涨幅 {_num(p.get('p25'), '%', True)} / 竞价额 {_wan(p.get('amt25_yuan'))}"
            sell_time = _sell_time_label(strategy['name'])
            sell = f'次日 {sell_time} 退出' if sell_time else '卖出时间未知'
            instruction = f"09:30:05 卖一挂单买入；{sell}；原因：{reason} {p.get('tag') or ''}"
            lines.append(f'{name} | {detail} | {instruction}')
            html_instruction = '今日冷却跳过，不执行买入；原计划：' + instruction if cooled_pick else instruction
            cards.append(_signal_card(name, _badge(short_name, 'neutral' if cooled_pick else 'buy') + cool_label, f'09:25价 {_mono(_num(p.get("price25")))} / 涨幅 {_mono(_num(p.get("p25"), "%", True), f"color:{_color(p.get('p25'))}")} / 竞价额 {_mono(_wan(p.get("amt25_yuan")))}', html_instruction, cooled=cooled_pick))
    note = '高位竞价开盘2分续强需等待 09:30-09:32 动量确认，09:32 单独发送。'
    v1_enabled = payload.get('v1_enabled', True)
    if v1_enabled:
        lines.append(note)
    else:
        lines.append('统一组合仓控已启用' if unified.get('enabled') else '竞价预判模式')
    header = _compact_header('09:26', trade_date, total, _ice_gate(payload) if show_ice else '')
    risk_cards = _compact_warning(payload)
    footer = _footer('高位竞价2分续强需等待 · 09:30-09:32 动量确认 · 09:32 单独发送 <span>09:26</span>' if v1_enabled else ('统一组合仓控已启用' if unified.get('enabled') else '竞价预判模式'))
    body = header + unified_html + risk_cards + (''.join(cards) or _empty_picks()) + '<div style="font-weight:700;margin:5px 0 3px">策略扫描状态</div><div class="strategy-grid" style="display:flex;flex-wrap:wrap;gap:4px">' + ''.join(scans) + '</div>' + footer
    return _message(subject, lines, recipients, _compact_page(body))


def build_tld_0924_email(trade_date, payload, *, recipients, subject_prefix=None):
    picks = payload.get('picks') or []
    title = '【09:24 屠龙刀竞价】'
    subject = _subject(title + _pick_view(picks), {}, subject_prefix)
    weight = _num(payload.get('single_slot_weight_pct'), '%')
    instruction = f'09:24:20~09:25:00 挂限价单集合竞价买入，上限为09:24价×1.03且不超涨停价；单票建议仓位 {weight}，次日09:45卖出。'
    gate = f"今日候选池 {payload.get('pool_count', '未知')} 只(≤30稀缺区) · 创伤记忆正常开启"
    lines = [subject, gate, instruction]
    cards = []
    for p in picks:
        title = f"{p['symbol']} {p.get('name') or '未知'}"
        detail = (f"09:24现价 {_num(p.get('px_24'))}；建议竞价上限价 {_num(p.get('limit_order_px'))}；"
                  f"09:24涨幅 {_num(p.get('chg_24'), '%', True)}；09:20→09:24拉升 {_num(p.get('d_chg_20_24'), '%', True)}；"
                  f"前日大涨 {_num(p.get('pct_chg_t2'), '%', True)} / 成交额 {_num(p.get('amt_t2_yi'), '亿元')}；"
                  f"昨日回调 {_num(p.get('pct_chg_t1'), '%', True)} / 主力净流比 {_num(p.get('dde_ratio_t1'), '%', True)}")
        amount = p.get('match_amt_24_wan')
        if isinstance(amount, (int, float)) and not isinstance(amount, bool) and math.isfinite(amount):
            detail += f'；09:24匹配额 {amount:.1f}万'
            if amount < 100.0:
                detail += '（竞价偏薄注意滑点）'
        lines.append(f'{title} | {detail}')
        cards.append(_signal_card(title, f'<strong style="font-size:18px;color:#DC2626">竞价买入 · 建议仓位 {_esc(weight)}</strong>', _esc(detail), instruction))
    notice = f'<div style="background:#ECFDF5;color:#047857;padding:10px;margin-bottom:8px;font-weight:700">{_esc(gate)}<br>{_esc(instruction)}</div>'
    body = _compact_header('09:24', trade_date, len(picks), '屠龙刀竞价') + notice + (''.join(cards) or _empty_picks())
    return _message(subject, lines, recipients, _compact_page(body))


def build_v1_open_email(trade_date, payload, *, recipients, subject_prefix=None):
    picks = payload.get('picks') or []
    subject = _subject('【09:32 开盘策略】' + _pick_view(picks), payload, subject_prefix)
    instruction = '高位竞价开盘2分续强：09:32:05 卖一挂单等权买入，次日 09:31:30 退出。'
    count = payload.get('sev_pos_trigger_count')
    warning = _warning_text(payload) + (' (缩容Top-1)' if payload.get('high_board_crowd_alert') is True else '') if _alert(payload) else ''
    lines = [subject, *_risk_lines(payload), instruction]
    cards = []
    for p in picks:
        name = f"{p['symbol']} {p.get('name') or '未知'}"
        detail = f"09:32价 {_num(p.get('price32'))} / 涨幅 {_num(p.get('p32'), '%', True)}；09:25涨幅 {_num(p.get('p25'), '%', True)} / 竞价额 {_wan(p.get('amt25_yuan'))}"
        reason = f"买入原因：开盘2分钟续强 {p.get('tag') or ''}"
        lines.append(f'{name} | {detail} | {reason} | {instruction}')
        cards.append(_signal_card(name, _badge('V1', 'buy'), f'09:32价 {_mono(_num(p.get("price32")))} / 涨幅 {_mono(_num(p.get("p32"), "%", True), f"color:{_color(p.get('p32'))}")}；09:25涨幅 {_mono(_num(p.get("p25"), "%", True), f"color:{_color(p.get('p25'))}")} / 竞价额 {_mono(_wan(p.get("amt25_yuan")))}', reason + '；' + instruction))
    body = _compact_header('09:32', trade_date, len(picks), '开盘抢筹') + _compact_warning(payload) + (''.join(cards) or _empty_picks()) + _single_scan('V1', picks)
    return _message(subject, lines, recipients, _compact_page(body))


def _comparison(value, threshold, unit, digits=2):
    if not isinstance(value, (int, float)):
        return f'未知 vs {threshold:.{digits}f}{unit}'
    relation = '≥' if value >= threshold else '<'
    return f'{value:.{digits}f}{unit} {relation} {threshold:.{digits}f}{unit}'


def _preopen_summary(artifact, records):
    if not isinstance(artifact, dict):
        return []
    lines = [f"监管={artifact.get('regulatory_regime', '未知')} | 重点监控={artifact.get('active_monitoring_count', '未知')} | 新增={_named_symbols(artifact, 'newly_monitored_symbols') or '无'}"]
    if 'sev_pos_trigger_count' in artifact:
        alert = artifact.get('high_board_crowd_alert')
        status = '高标退潮预警' if alert is True else '无预警' if alert is False else '预警状态未知'
        names = _named_symbols(artifact, 'sev_pos_trigger_symbols') or '无'
        lines.append(f"监管偏离撞线: {artifact['sev_pos_trigger_count']}家 [{names}] -> {status}")
    symbols = set()
    for record in records.values():
        symbols.update(p.get('symbol') for p in record.get('positions', []))
        symbols.update(t.get('symbol') for t in record.get('execution', {}).get('trades', []))
        symbols.update(p[0] for p in record.get('selection', {}).get('picks', []) if p)
    for symbol in sorted(s for s in symbols if s):
        tag = (artifact.get('dt_seat_tags') or {}).get(symbol)
        if not isinstance(tag, dict): continue
        hints = []
        if tag.get('has_inst_or_hq_sell'): hints.append('卖方含机构/总部：平开注意09:30抢跑')
        if tag.get('has_lhasa_buy'): hints.append('拉萨买入：低开反抽留意减仓')
        if tag.get('has_inst_buy'): hints.append('机构买入：平开可观察持有')
        if tag.get('has_premium_buy'): hints.append('优质席位买入')
        if tag.get('has_toxic_buy'): hints.append('谨慎席位买入')
        lines.append(f"{symbol}：{'；'.join(hints) or '龙虎榜上榜，关注次日开盘'}")
    return lines


def _render_extreme_radar(row):
    tag = row.get('extreme_radar_tag')
    styles = {'BOT_CLEAR': ('熊底真出清', '#047857', '#ecfdf5'),
              'FAKE_BOT': ('熊市假出清·防接飞刀', '#b91c1c', '#fef2f2'),
              'TOP_DUMP_EXTREME': ('反手砸盘极值', '#b45309', '#fffbeb')}
    if tag not in styles:
        return '', ''
    label, color, background = styles[tag]
    def value(key, fmt='.2f', scale=1):
        v = row.get(key)
        return format(v * scale, fmt) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else '—'
    pct = value('core_ld_pry_w', '.1f', 100)
    ratio = value('ld_peak_pry_ratio', '.1f', 100)
    yld = value('yld_45')
    if tag == 'BOT_CLEAR':
        detail = f"锚点撬板 {pct}%({value('core_pry_cnt', '.0f')}/{value('core_deep_cnt', '.0f')}) ｜ 跌停撬开比 {ratio}% ｜ 昨跌停45 {yld}%"
    elif tag == 'FAKE_BOT':
        detail = f'昨跌停45 {yld}% ｜ 锚点撬板 {pct}% ｜ 跌停撬开比 {ratio}%'
    else:
        detail = f"反手砸盘归一 {value('active_dump_impulse_volnorm', '.4f')} ({value('active_dump_impulse', '.4f')}pp) ｜ 锚点炸板 {value('core_lu_crack_w', '.1f', 100)}%"
    hits = row.get('extreme_radar_hits')
    if tag != 'FAKE_BOT' and isinstance(hits, list) and hits:
        detail += ' ｜ ' + '、'.join(str(hit) for hit in hits[:3])
    line = f'极值雷达：{label} ｜ {detail}'
    return f'<div style="background:{background};color:{color};padding:6px 8px;margin:4px 0;font-size:13px">{_esc(line)}</div>', line


def _render_evolution_banner(evolution_summary, *, trade_date=None):
    if not isinstance(evolution_summary, dict) or not isinstance(evolution_summary.get('latest'), dict) or not evolution_summary['latest']:
        return '', ''
    row = evolution_summary['latest']
    if trade_date is not None and row.get('trade_date') != trade_date:
        return '', ''
    label, color, background = {
        'DIV45_BLEED': ('大票抽血背离警报', '#b91c1c', '#fef2f2'),
        'OLD_HOT_CLIMAX': ('老热高潮慎追', '#b45309', '#fffbeb'),
        'WEAK_FLOW_CAUTION': ('弱流慎追(净流<25亿)', '#b45309', '#fffbeb'),
        'CAPITULATION_CLEARING': ('旧王摆烂真出清', '#047857', '#ecfdf5'),
    }.get(row.get('evolution_alert'), ('常规轮动', '#334155', '#f8fafc'))
    def value(key, fmt):
        v = row.get(key)
        return format(v, fmt) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else '—'
    trap = {True: '有', False: '无'}.get(row.get('prev2d_had_bull_trap'), '—')
    bias = {'BULLISH_CLEAR': '偏多出清', 'CAUTION_OVERHEAT': '谨慎防回撤', 'NEUTRAL': '中性轮动'}.get(evolution_summary.get('next_day_bias'), '—')
    title = f"演化天气({row['trade_date']})" if row.get('trade_date') else '演化天气'
    line = (f"{title}：{label} ｜ 前序恶化 {value('prev1_distress', '.2f')} / {value('distress_worsening_streak', '.0f')}连日 / 骗炮 {trap}"
            f" ｜ 旧2B+/昨热45 {value('y2bp_45', '.2f')} / {value('yhot_top3_45', '.2f')} ｜ Top5板块净流 {value('hp_45_top5_net_yi', '.1f')}亿"
            f" ｜ 净Div45 {value('clean_div45', '.2f')} ｜ 出清分 {value('clearing_score', '.2f')} ｜ 次日偏向 {bias}")
    html = f'<div style="background:{background};color:{color};padding:6px 8px;margin:4px 0;font-size:13px">{_esc(line)}</div>'
    inertia = {'ROTATION_INERTIA': '温和轮动', 'RETREAT_INERTIA': '防守退潮', 'MAIN_UP_INERTIA': '主升惯性'}.get(row.get('regime_inertia_prev'))
    quadrant = {'QUAD_A_MAIN_FLOW': '增量主线（主攻）', 'QUAD_B_ROTATION': '宽基轮动',
                'QUAD_C_ICE': '极寒冰点', 'QUAD_D_CASH': '弱流抽血（空仓避险）'}.get(row.get('router_quadrant'))
    details = ([f'情绪惯性：{inertia}'] if inertia else []) + ([f'开盘象限：{quadrant}'] if quadrant else [])
    if details:
        detail = ' ｜ '.join(details)
        html += f'<div style="color:#475569;padding:2px 8px;font-size:13px">{_esc(detail)}</div>'
        line += '\n' + detail
    radar_html, radar_line = _render_extreme_radar(row)
    return html + radar_html, line + ('\n' + radar_line if radar_line else '')


def _cyb_mail_text(value):
    for source, target in (('cyb_20cm_space_1b', '创业板首板破局'),
                           ('lkl_space_dragon', '换代真龙'),
                           ('lkl_first_break_rebound', '首断反核'),
                           ('CYB_1B_ON', '创业板首板门控开启'),
                           ('CYB_1B_OFF', '创业板首板门控关闭'),
                           ('LKL_A_ON', '换代真龙门控开启'), ('LKL_A_OFF', '换代真龙门控关闭'),
                           ('LKL_B_ON', '首断反核门控开启'), ('LKL_B_OFF', '首断反核门控关闭'),
                           ('ABOVE_PREV', '高度突破')):
        value = value.replace(source, target)
    return value


def build_intraday_shadow_email(trade_date, decisions, *, recipients, subject_prefix=None, evolution_summary=None):
    records = _by_name(decisions)
    catalog = spec_by_name()
    sector_record = next((r for name, r in records.items() if getattr(catalog.get(name), 'uses_sector_funnel', False)), None)
    main = sector_record or next(iter(records.values()))
    show_sector = bool(sector_record or any('theme_pool' in (r.get('selection', {}).get('funnel_counts') or {}) or r.get('selection', {}).get('theme_details') or any(e.get('theme') for e in r.get('selection', {}).get('evidence', []) if isinstance(e, dict)) for r in records.values()))
    regime, selection = main['regime'], main['selection']
    metrics, raw = regime['metrics'], main.get('regime_raw', {})
    trades = main['execution']['trades']
    buys = sum(t['side'] == 'BUY' for t in trades)
    sells = sum(t['side'] == 'SELL' for t in trades)
    groups = [(name, [{'symbol': t['symbol'], 'name': (record.get('stock_names') or {}).get(t['symbol'])} for t in record['execution']['trades'] if t['side'] == 'BUY']) for name, record in records.items()]
    market_history = raw.get('preopen_market_history') or {}
    group_map = dict(groups)
    latest = (evolution_summary or {}).get('latest') or {}
    quadrant = {'QUAD_D_CASH': '弱流抽血空仓', 'QUAD_A_MAIN_FLOW': '增量主线',
                'QUAD_B_ROTATION': '宽基轮动', 'QUAD_C_ICE': '极寒冰点'}.get(latest.get('router_quadrant'))
    router_name = next((name for name in ('router_v2_0_sharp', 'router_v1_1_inertia', 'router_v1_0_toolbox') if name in group_map), None)
    router_label = records[router_name].get('regime', {}).get('label') if router_name else None
    viewpoint = quadrant or _ROUTER_LABEL_ZH.get(router_label) or ('全策略空仓观望' if not any(p for _, p in groups) else '早盘信号触发')
    unified_name = 'unified_ab50_dtcool0'
    if router_name or unified_name in group_map:
        core = ([f'{"锋利路由" if router_name == "router_v2_0_sharp" else "路由"}{len(group_map[router_name])}只'] if router_name else []) + ([f'统一{len(group_map[unified_name])}只'] if unified_name in group_map else [])
        core_count = sum(len(group_map[name]) for name in (router_name, unified_name) if name in group_map)
        sub_picks = _unique_picks([p for name, picks in groups if name not in (*ROUTER_PORTFOLIO_NAMES, unified_name) for p in picks])
        if not core_count and sub_picks:
            core.append(f'子柱{len(sub_picks)}只')
        pick_summary = '/'.join(core) if core_count or sub_picks else ''
    elif len(groups) == 1:
        name, picks = groups[0]
        pick_summary = _short_name(name) + (_pick_view(picks) if picks else '无买点')
    else:
        picks = _unique_picks([p for _, ps in groups for p in ps])
        pick_summary = _pick_view(picks) if picks else ''
    subject = _subject('【09:45 早盘策略】' + viewpoint + (f' · {pick_summary}' if pick_summary else ''), market_history, subject_prefix)
    funnel = selection['funnel_counts']
    keys = ('theme_pool', 'after_universe', 'after_landmine', 'after_buyable', 'after_guardrails', 'selected', 'gem_count')
    labels = ('板块池', '主板/创业板非ST', '剔2板+/炸板', '可买', '护栏', '精选 Top5')
    if 'after_landmine' not in funnel:
        keys = ('theme_pool', 'after_universe', 'after_buyable', 'selected', 'gem_count')
        labels = ('板块池', '主板/创业板非ST', '可买', '精选 Top5')
    funnel_text = ' → '.join(f'{label} {funnel.get(key, "未知")}' for label, key in zip(labels, keys)) + f" (创业板 {funnel.get('gem_count', '未知')}只)"
    if 's1_selected' in funnel and 'theme_pool' not in funnel:
        keys = ('s1_selected', 's2_selected', 'selected')
        funnel_text = f"S1昨弱今强 {funnel.get('s1_selected', 0)}只 + S2低开回流 {funnel.get('s2_selected', 0)}只 → 合并去重 {funnel.get('selected', 0)}只"
    badge = {'TFD45_ON': ('强趋势分歧·触发', '#d93025'), 'TFD45_OFF': ('强趋势分歧·空仓', '#6b7280'), 'EGC45_ON': ('预期差容量·触发', '#d93025'), 'EGC45_OFF': ('预期差容量·空仓', '#6b7280'), 'WARM_SOLO': ('偏暖独秀·满仓', '#d93025'), 'COLD_SOLO': ('偏冷独秀·半仓', '#b45309'), 'CROWDED': ('混战打架·空仓', '#6b7280'), 'RED': ('偏冷防御·空仓', '#188038'), 'BEAR_ICE': ('冰点策略', '#2563eb'), 'AUCTION_ON': ('竞价策略', '#b45309'), 'UNIFIED_ACTIVE': ('统一组合运行', '#2563eb'), 'UNIFIED_IDLE': ('统一组合空仓', '#6b7280'), 'DRAIN_EXIT': ('清仓退出·只卖不买', '#b45309'), 'UNIFIED_DRAIN': ('统一组合清仓·只卖不买', '#b45309')}.get(regime['label'], (regime['label'], '#6b7280'))
    gap, temp, top = metrics.get('gap'), metrics.get('temperature'), metrics.get('top100_avg_pct')
    top_cmp = '未知 vs -1.0%' if not isinstance(top, (int, float)) else f"{top:.2f}% {'>' if top > -1 else '≤'} -1.0%"
    explain = f"独秀差 {_comparison(gap, .60, 'pp')}；情绪温度 {_comparison(temp, 45, '°', 0)}；昨日 TOP100 {top_cmp}。"
    if regime['label'] in ('BULL', 'BULL_EMERGENCY_EXIT', 'BEAR_CASH', 'BEAR_GREEN', 'BASELINE_ON', 'BEAR_ICE', 'AUCTION_ON'):
        explain = f"宏观状态 {raw.get('macro_state', '未知')}（截至 {raw.get('macro_as_of', '未知')}）；温度 {_num(temp, '°')}；TOP100 {_num(top, '%', True)}。"
    if regime['label'] in ('EGC45_ON', 'EGC45_OFF', 'TFD45_ON', 'TFD45_OFF'):
        explain = f"09:45分化度 div45={_num(metrics.get('div45'))}（阈值 <3.50）；S1昨弱今强 {metrics.get('s1_count', 0)}只 + S2低开回流 {metrics.get('s2_count', 0)}只 → 合并 {metrics.get('union_count', 0)}只。"
    if regime.get('reasons'):
        explain += ' 原因：' + ', '.join(regime['reasons'])
    exp_pct = regime['target_exposure'] * 100 if regime.get('target_exposure') is not None else None
    max_w_pct = regime['max_single_weight'] * 100 if regime.get('max_single_weight') is not None else None
    header = f'<div style="padding-bottom:8px"><span style="font-size:15px;font-weight:700;color:#111827">影子策略 · {_esc(trade_date)} 09:46</span> <span style="background:{badge[1]};color:#fff;border-radius:10px;padding:2px 8px;font-size:14px;margin-left:6px">{_esc(regime["label"] + " " + badge[0])}</span> <span style="color:#6b7280;margin-left:6px">买{buys} / 卖{sells}</span></div>'
    env_html = _kpis([('09:45温度', _num(temp, '°'), _color(temp)),
                      ('昨日TOP100', _num(top, '%', True), _color(top)),
                      ('独秀差 gap', _num(gap, 'pp'), _color(gap)),
                      ('目标仓位 / pos20', _num(exp_pct, '%', digits=0) + ' / ' + _num(raw.get('pos20_med')), '#0F172A')])
    details = selection.get('theme_details') or [{'theme': t, 'p45': None} for t in selection['themes']]
    pills = ' '.join(f'<span style="display:inline-block;background:#f3f4f6;border-radius:4px;padding:2px 6px;margin-right:4px">{_esc(t["theme"])} <strong style="color:{_color(t.get("p45"))}">{_esc(_num(t.get("p45"), "%", True))}</strong></span>' for t in details) or '无'
    funnel_html = f'<div style="color:#4b5563;margin-top:4px;font-size:14px">漏斗：{_esc(funnel_text)}</div>'
    equity_ref = main['execution'].get('equity_before_buys') or main['execution'].get('cash') or 1_000_000.0
    buy_by_sym = {t['symbol']: t for t in trades if t['side'] == 'BUY'}
    rows = []
    candidate_evidence = [] if main.get('strategy') in ROUTER_PORTFOLIO_NAMES else selection.get('evidence', [])
    if main.get('strategy') == 'unified_ab50_dtcool0':
        required = {'rank', 'symbol', 'name', 'theme', 'board', 'ret_25', 'ret_45', 'path_25_45', 'norm_accel', 'intraday_pos_45', 'amt_45_yi', 'ask1', 'prev_streak', 'prev_broken'}
        candidate_evidence = next(([e for e in r['selection'].get('evidence', []) if required <= e.keys()] for name, r in records.items() if name != 'unified_ab50_dtcool0' and any(required <= e.keys() for e in r['selection'].get('evidence', []))), [])
    for e in candidate_evidence:
        bt = buy_by_sym.get(e['symbol'])
        if main.get('strategy') in ('tld_auction_lift', 'lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b'):
            rows.append([_esc(e['symbol']), _esc(e.get('name') or ''), _esc(f"09:24涨幅 {_num(e.get('chg_24'), '%', True)}；拉升 {_num(e.get('d_chg_20_24'), '%', True)}")])
            continue
        if main.get('strategy') == 'solo_vol3x_lift35':
            rows.append([_esc(e['rank']), _esc(e['symbol']), _esc(e.get('reason', ''))])
            continue
        if bt:
            amt = bt['qty'] * bt['price']
            pos_cell = f"<strong style='color:#d93025'>{amt/equity_ref*100:.1f}% / {_wan(amt)}</strong>"
        else:
            pos_cell = '<span style="color:#9ca3af">0% / 未买</span>'
        rows.append([
            _esc(e['rank']),
            f"<strong>{_esc(e['symbol'])}</strong> {_esc(e['name'])}",
            _esc(e['theme'] + '·' + e['board']),
            f"{_esc(_num(e['ret_25'], '%', True))}→<strong style='color:{_color(e['ret_45'])}'>{_esc(_num(e['ret_45'], '%', True))}</strong> ({_esc(_num(e['path_25_45'], 'pp', True))})",
            _esc(_num(e['norm_accel'], signed=True, digits=3)),
            _esc(_num(e['intraday_pos_45'])),
            _esc(_num(e['amt_45_yi'], '亿')),
            _esc(_num(e['ask1'])),
            pos_cell,
            _esc(f"{e['prev_streak']}板/炸{e['prev_broken']}"),
        ])
    trigger_line = f'<div style="margin-bottom:5px;color:#374151">{_esc(explain)}</div>'
    if regime['target_exposure'] == 0:
        trigger_line += '<div style="background:#fef2f2;color:#b91c1c;padding:4px 8px;border-radius:4px;margin-bottom:5px">未触发买点，今日空仓观望 · 今日候补观察（未买入）</div>'
    evidence_labels = ['代码', '标的', '竞价情况'] if main.get('strategy') in ('tld_auction_lift', 'lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b') else ['#', '标的', '选股原因'] if main.get('strategy') == 'solo_vol3x_lift35' else ['#', '标的', '板块/板', '09:25→09:45(加速)', '归一化分', '承接', '09:45成交额', '卖一价', '买入仓位/金额', '昨日基因']
    evidence_table = ''.join(_compact_card('<br>'.join(f'{_esc(label)}：{cell}' for label, cell in zip(evidence_labels, row))) for row in rows) if rows else '<div style="color:#6b7280">暂无通过护栏的候选</div>'
    compare = []
    lines = [f'影子策略 {trade_date}', '大盘环境与因子 10：', f"temp45={temp} top100={top} gap={gap} pos20={raw.get('pos20_med')} regime={regime['label']} target_exposure={regime['target_exposure']}", explain, 'B1 Top3 主线板块：' + ', '.join(str(t['theme']) + ' ' + _num(t.get('p45'), '%', True) for t in details), '选股漏斗：' + funnel_text, '漏斗明细：' + ' → '.join(f'{key}={funnel.get(key, "未知")}' for key in keys)]
    if not show_sector:
        lines = [f'影子策略 {trade_date}']
    if show_sector and regime['target_exposure'] == 0:
        lines.append('今日环境未满足出手条件，坚决空仓观望；今日候补观察（未买入）')
    for e in ([] if main.get('strategy') in ROUTER_PORTFOLIO_NAMES else selection.get('evidence', [])):
        lines.append('买入证据：' + ' | '.join(f'{k}={v}' for k, v in e.items()))
    for name in records:
        record, execution = records[name], records[name]['execution']
        names = record.get('stock_names', {})
        positions = _positions(record.get('positions', []), names)
        trade_lines = [f"{t['symbol']} {names.get(t['symbol'], '名称未知')} {t['side']} 价格={t['price']:.2f} 数量={t['qty']:.2f} 金额={_wan(t['qty']*t['price'])} 手续费={t['fee']:.2f}" for t in execution['trades']]
        compact_trades = [f"{t['side']} {t['symbol']}{names.get(t['symbol'], '')} @{t['price']:.2f} ({_wan(t['qty']*t['price'])})" for t in execution['trades']]
        trade_lines = [line.replace(' BUY ', ' 买入 ').replace(' SELL ', ' 卖出 ') for line in trade_lines]
        compact_trades = [line.replace('BUY ', '买入 ').replace('SELL ', '卖出 ') for line in compact_trades]
        lines.append(f"\n{_short_name(name) if name in ROUTER_PORTFOLIO_NAMES else name}：现金={execution['cash']:.2f} 持仓={positions}")
        if name in ROUTER_PORTFOLIO_NAMES:
            lines.append(_router_status(record))
        lines.extend(trade_lines or ['无买卖'])
        cooled = name == 'unified_ab50_dtcool0' and record['regime'].get('metrics', {}).get('dt_cooled')
        if cooled:
            lines.append('dt连日冷却跳过')
        compare.append([f"<strong>{_esc(_short_name(name) if name in ROUTER_PORTFOLIO_NAMES else name)}</strong>", _esc((_router_status(record) if name in ROUTER_PORTFOLIO_NAMES else record['regime']['label']) + (' · dt连日冷却跳过' if cooled else '')), '<br>'.join(_esc(t) for t in compact_trades) or '无', _esc(_wan(execution['cash'])), _esc(positions)])
    preopen_artifact = raw.get('preopen_market_history')
    if isinstance(preopen_artifact, dict) and 'dt_s3_seat_follow' not in records:
        preopen_artifact = {**preopen_artifact, 'dt_seat_tags': {}}
    preopen_lines = _preopen_summary(preopen_artifact, records)
    lines.extend(_risk_lines(market_history))
    if preopen_lines: lines.extend(['\n盘前监管与龙虎榜提示' if 'dt_s3_seat_follow' in records else '\n盘前监管提示', *preopen_lines])
    sources = main.get('source_metadata') or {}
    provenance = '；'.join(f'{k}={sources.get(k, "未知")}' for k in ('membership', 'kaipan', 'stock_names'))
    lines.append('\n数据来源：' + provenance + '；只读影子策略，不构成交易指令。')
    header = _compact_header('09:46', trade_date, next((len(picks) for name, picks in groups if name == 'unified_ab50_dtcool0'), sum(len(picks) for _, picks in groups)), (_router_status(main) if main.get('strategy') in ROUTER_PORTFOLIO_NAMES else f"{regime['label']} {badge[0]}"))
    buy_cards = []
    sub_cards = []
    has_unified = 'unified_ab50_dtcool0' in records
    primary_name = unified_name if has_unified else router_name
    action_cards = []
    scans = []
    for strategy_name, record in sorted(records.items(), key=lambda pair: pair[0] != router_name):
        buys_for_strategy = [t for t in record['execution']['trades'] if t['side'] == 'BUY']
        short = _short_name(strategy_name)
        status = '买入' if buys_for_strategy else '空仓'
        scans.append(f'<div class="compact-col" style="box-sizing:border-box;flex:1 1 48%;width:48%;padding:3px 5px;background:#f8fafc;border:1px solid #e5e7eb;border-radius:5px"><strong>{_esc(short)}</strong> {_badge(status, 'buy' if buys_for_strategy else 'neutral')}</div>')
        if strategy_name == primary_name or (not primary_name and len(records) == 1):
            for trade in record['execution']['trades']:
                if trade['side'] == 'SELL':
                    symbol = trade['symbol']
                    title = f"{symbol} {(record.get('stock_names') or {}).get(symbol) or '未知'}"
                    action_cards.append(_signal_card(title, '<strong style="font-size:18px;color:#047857">卖出 · 落袋</strong>', f"卖出价格 {_mono(_num(trade.get('price')))} / 卖出金额 {_mono(_wan(trade['qty'] * trade['price']))}", '已执行卖出', accent='#059669'))
            sold = {t['symbol'] for t in record['execution']['trades'] if t['side'] == 'SELL'}
            for position in record.get('positions', []):
                if (strategy_name == 'lkl_space_dragon' or position.get('origin') == 'lkl_space_dragon') and position.get('held_prev_close_lu') is True and position.get('buy_date') and position['buy_date'] < str(trade_date) and position['symbol'] not in sold:
                    symbol = position['symbol']
                    action_cards.append(_signal_card(f"{symbol} {(record.get('stock_names') or {}).get(symbol) or '未知'}", '<strong style="font-size:18px;color:#B45309">格局持有 · 昨日封板不卖</strong>', '', '持有中', accent='#D97706'))
        for trade in buys_for_strategy:
            symbol = trade['symbol']
            name = (record.get('stock_names') or {}).get(symbol) or '未知'
            evidence = next((e for e in record['selection'].get('evidence', []) if e.get('batch_id') == trade.get('batch_id') and e.get('symbol') == symbol), {})
            if not evidence:
                evidence = next((e for e in record['selection'].get('evidence', []) if e.get('symbol') == symbol), {})
            weight = evidence.get('weight_pct') if strategy_name in (*ROUTER_PORTFOLIO_NAMES, 'unified_ab50_dtcool0') else None
            if strategy_name not in (*ROUTER_PORTFOLIO_NAMES, 'unified_ab50_dtcool0'):
                intent = next((i for i in record.get('intents', []) if i.get('side') == 'BUY' and i.get('symbol') == symbol), {})
                target = intent.get('target_weight')
                equity = record['execution'].get('equity_before_buys')
                weight = target * 100 if isinstance(target, (int, float)) else trade['qty'] * trade['price'] / equity * 100 if isinstance(equity, (int, float)) and equity > 0 else None
            action = f'买入 · 仓位 {_num(weight, "%", digits=1)}'
            action_html = f'<strong style="font-size:18px;font-weight:700;color:#DC2626">{_esc(action)}</strong>'
            if strategy_name in (*ROUTER_PORTFOLIO_NAMES, 'unified_ab50_dtcool0'):
                detail = f"价格 {_num(trade.get('price'))} / 来源 {evidence.get('origin_short', '未知')} / 仓位 {_num(evidence.get('weight_pct'), '%')} ({_wan(evidence.get('amount_yuan'))})"
                metrics_html = f'价格 {_mono(_num(trade.get("price")))} / 来源 {_esc(evidence.get("origin_short", "未知"))} / 仓位 {_mono(_num(evidence.get("weight_pct"), "%"))} ({_mono(_wan(evidence.get("amount_yuan")))})'
                lines.append(f'{symbol} {name} | {detail}')
            else:
                detail = f"价格 {_num(trade.get('price'))} / 涨幅 {_num(evidence.get('ret_45'), '%', True)} / 竞价额 {_wan(evidence.get('amt25_yuan'))}"
                metrics_html = f'价格 {_mono(_num(trade.get("price")))} / 涨幅 {_mono(_num(evidence.get("ret_45"), "%", True), f"color:{_color(evidence.get('ret_45'))}")} / 竞价额 {_mono(_wan(evidence.get("amt25_yuan")))}'
            if strategy_name not in (*ROUTER_PORTFOLIO_NAMES, 'unified_ab50_dtcool0') and evidence.get('amt25_yuan') is None and evidence.get('amt_45_yi') is not None:
                detail = f"价格 {_num(trade.get('price'))} / 涨幅 {_num(evidence.get('ret_45'), '%', True)} / 09:45额 {_num(evidence.get('amt_45_yi'), '亿')}"
                metrics_html = f"价格 {_mono(_num(trade.get('price')))} / 涨幅 {_mono(_num(evidence.get('ret_45'), '%', True))} / 09:45额 {_mono(_num(evidence.get('amt_45_yi'), '亿'))}"
            metrics_html = action_html + '<br>' + metrics_html
            reason = _router_status(record) if strategy_name in ROUTER_PORTFOLIO_NAMES else '、'.join(record['regime'].get('reasons') or []) or '策略条件满足'
            content = f'<strong style="font-size:16px">{_esc(symbol)} {_esc(name)}</strong> {_badge(short, 'buy')} {action_html}<br>{_esc(detail)}<br>买入原因：{_esc(reason)}'
            if has_unified and strategy_name != 'unified_ab50_dtcool0':
                sub_cards.append(_ledger(content))
            else:
                origin = evidence.get('origin', strategy_name)
                timing = {'cyb_20cm_space_1b': '09:25 竞价买；次日 09:45 卖出', 'tld_auction_lift': '09:25 竞价买；次日 09:45 退出', 'lkl_space_dragon': '09:25 竞价买；涨停格局持有，首次断板次日 09:45 卖出', 'lkl_first_break_rebound': '09:25 竞价买；次日 09:45 卖出', 'tfd45_trend_dip': '09:45:43 买入；次日 09:45:05 退出', 'egc45_evo_gated': '09:45:43 买入；次日 09:45:05 退出', 'egc45_expectation_gap': '09:45:43 买入；次日 09:45:05 退出', 'c6_300_ice_pos20_top5': '09:30:05 买入；次日 09:45 退出', 'dt_s3_seat_follow': '09:30:05 买入；次日 09:45 退出', 'b1_dual_green': '09:45 买入；退出时间以策略为准'}.get(origin, '买入与退出时间以策略为准')
                buy_cards.append(_signal_card(f'{symbol} {name}', action_html + ' ' + _badge(short, 'unified' if has_unified else 'buy'), metrics_html, timing + '；买入原因：' + reason, accent='#1D4ED8' if has_unified else '#DC2626'))
    cand_cards = evidence_table if main.get('strategy') in ('solo_vol3x_lift35', 'tld_auction_lift', 'lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b') else ''.join(_ledger(
        f"<strong>#{row[0]}</strong> {row[1]} {_badge(row[2])}<br>"
        f"09:25→09:45 {row[3]} ｜ 归一化分 {row[4]} ｜ 09:45成交额 {row[6]} ｜ 卖一 {row[7]} ｜ 昨日基因 {row[9]}"
    ) for row in rows) if rows else '<div style="color:#6b7280">暂无通过护栏的候选</div>'
    compare_cards = ''.join(_ledger(
        f"<strong>{_esc(_short_name(r_name))}</strong> {_badge(c_row[1])}<br>"
        f"买卖：{c_row[2]} ｜ 现金：{c_row[3]}<br>持仓：{c_row[4]}"
    , highlight=r_name == ('router_v2_0_sharp' if 'router_v2_0_sharp' in records else unified_name)) for r_name, c_row in sorted(zip(records, compare), key=lambda x: (x[0] != 'router_v2_0_sharp', x[0] != unified_name)))
    evolution_html, evolution_line = _render_evolution_banner(evolution_summary, trade_date=trade_date)
    if evolution_line:
        lines.insert(1, evolution_line)
    markup = _compact_page(
        header
        + (_section('统一组合实盘指令', ('<div style="color:#92400E;background:#FFFBEB;padding:8px">dt连日冷却跳过</div>' if records[unified_name]['regime'].get('metrics', {}).get('dt_cooled') else '') + (''.join(action_cards + buy_cards) or _empty_picks())) if has_unified else _section('锋利路由实盘指令', f'<strong>{_esc(_display_name(router_name))}</strong>' + (''.join(action_cards + buy_cards) or _empty_picks())) if router_name else (''.join(action_cards + buy_cards) or _empty_picks()))
        + evolution_html
        + _compact_warning(market_history)
        + (_section('子柱原始信号对照', ''.join(sub_cards)) if sub_cards else '')
        + '<div style="font-weight:700;margin:5px 0 3px">策略扫描状态</div><div class="strategy-grid" style="display:flex;flex-wrap:wrap;gap:4px">' + ''.join(scans) + '</div>'
        + (_section('大盘与板块', env_html + f'<div style="margin-top:4px">{pills}</div>{funnel_html}') + _section('候选观察', trigger_line + cand_cards) if show_sector else '')
        + _section('持仓对照', compare_cards)
        + _footer(f'来源：{_esc(provenance)} ｜ 只读影子验证，不构成交易指令')
    )
    if evolution_line:
        lines = [line.replace('未知', '—') for line in lines]
        markup = markup.replace('未知', '—')
    if {'egc45_expectation_gap', 'egc45_evo_gated'} & records.keys():
        lines = [line.replace('未知', '未提供') for line in lines]
        markup = markup.replace('未知', '未提供')
    if set(records) & set(ROUTER_PORTFOLIO_NAMES):
        lines = [line.replace('未知', '未提供') for line in lines]
        markup = markup.replace('未知', '未提供')
    if 'cyb_20cm_space_1b' in records:
        lines = [_cyb_mail_text(line) for line in lines]
        markup = _cyb_mail_text(markup)
    return _message(subject, lines, recipients, markup)


def _router_status(record):
    regime = record.get('regime') or {}
    status = _ROUTER_LABEL_ZH.get(regime.get('label'), '暂无路由判定')
    metrics = regime.get('metrics') or {}
    inertia = _INERTIA_LABEL_ZH.get(metrics.get('prev_inertia')) if metrics.get('use_inertia') else None
    return f'{inertia} · {status}' if inertia else status


def _router_chain(record):
    regime = record.get('regime') or {}
    metrics = regime.get('metrics') or {}
    inertia = _INERTIA_LABEL_ZH.get(metrics.get('prev_inertia'), '温和轮动') if metrics.get('use_inertia') else '无惯性路由'
    selection = record.get('selection') or {}
    if regime.get('label') == 'ROUTER_ACTIVE':
        themes = '、'.join(selection.get('themes') or []) or '路由策略'
        return f'{inertia} → {themes}({len(selection.get("picks") or [])}股)'
    return f'{inertia} → {_ROUTER_LABEL_ZH.get(regime.get("label"), "暂无路由判定")}'


def _trace_summary(record):
    regime = record.get('regime', {})
    if record.get('strategy') in ROUTER_PORTFOLIO_NAMES:
        status = _router_status(record)
        exp = regime.get('target_exposure', 0.0) * 100.0
        return {'label': status, 'exp': f'{exp:.0f}%', 'chain': _router_chain(record), 'themes': '、'.join(record.get('selection', {}).get('themes') or ()) or '无', 'trades': '见持仓'}
    metrics = regime.get('metrics', {})
    reasons = ', '.join(regime.get('reasons') or ()) or '条件满足'
    exp = regime.get('target_exposure', 0.0) * 100.0
    themes = ', '.join(record.get('selection', {}).get('themes') or ()) or '无'
    names = record.get('stock_names', {})
    trades = record.get('execution', {}).get('trades', [])
    trade_str = '；'.join(f"{t['side']} {t['symbol']}{names.get(t['symbol'], '')}@{t['price']:.2f}({_wan(t['qty']*t['price'])})" for t in trades) or '无买卖'
    parts = [f"判定={regime.get('label', '未知')}", f"目标仓位={exp:.0f}%"]
    if metrics.get('macro_state'):
        parts.append(f"宏观={metrics['macro_state']}")
    if isinstance(metrics.get('temperature'), (int, float)):
        parts.append(f"09:45温度={metrics['temperature']:.1f}°")
    parts.append(f"理由={reasons}")
    return {'label': regime.get('label', '未知'), 'exp': f'{exp:.0f}%', 'chain': ' → '.join(parts), 'themes': themes, 'trades': trade_str}


def build_daily_summary_payload(trade_date, intraday_decisions=None, eod_marks=None, macro_record=None):
    decisions = _by_name(intraday_decisions or {})
    marks = _by_name(eod_marks or {})
    names = list(dict.fromkeys([*decisions, *marks]))
    macro_keys = ('macro_state', 'mkt_ew_ret', 'mkt_ew_idx', 'mkt_ma20', 'above_ma20_pct', 'n_stocks')
    macro = {key: macro_record.get(key) for key in macro_keys} if macro_record else None
    strategies = []
    for name in names:
        rec = decisions.get(name, {})
        regime = rec.get('regime', {})
        exposure = regime.get('target_exposure')
        pct = round(exposure * 100) if isinstance(exposure, (int, float)) else None
        label = regime.get('label', '未知')
        reasons = regime.get('reasons') or []
        if name in ROUTER_PORTFOLIO_NAMES:
            chain = _router_chain(rec)
        elif label == 'UNIFIED_DRAIN':
            chain = '统一组合(清仓退出) → 只卖不买'
        elif label == 'DRAIN_EXIT':
            chain = '清仓退出(DRAIN) → 只卖不买'
        elif label in ('UNIFIED_ACTIVE', 'UNIFIED_IDLE'):
            metrics = regime.get('metrics') or {}
            selection = rec.get('selection') or {}
            themes = '/'.join(str(t) for t in selection.get('themes') or [])
            picks = selection.get('picks') or []
            mcap = metrics.get('morning_cap', 0.5)
            chain = f'统一组合(早盘≤{mcap * 100:g}%) → {themes or "无成交"}({len(picks)}股)' if label == 'UNIFIED_ACTIVE' else 'UNIFIED_IDLE → 空仓观望'
            if metrics.get('dt_cooled'):
                chain += '（dt连日冷却跳过）'
        elif pct == 0:
            chain = f"{reasons[0] if reasons else label} → 空仓观望"
        elif pct is None:
            chain = '盘中决策未知'
        else:
            metrics = regime.get('metrics') or {}
            if label == 'EGC45_ON':
                prefix = '预期差双模(减半)' if 'CROWD_ALERT_HALF' in reasons else '预期差双模(S1+S2)'
            elif label == 'BASELINE_ON':
                prefix = '无门控基线'
            elif label == 'BEAR_ICE':
                temp = metrics.get('prev_eod_temp')
                prefix = 'BEAR_ICE' + (f'（前日 {temp:.1f}°）' if isinstance(temp, (int, float)) else '')
            elif label == 'AUCTION_ON':
                prefix = 'AUCTION_ON 竞价信号'
            elif label == 'BEAR_GREEN':
                temp = metrics.get('temperature')
                prefix = 'BEAR + 09:45 GREEN' + (f'({temp:.1f}°)' if isinstance(temp, (int, float)) else '')
            else:
                prefix = reasons[0] if reasons else label
            selection = rec.get('selection') or {}
            themes = '/'.join(str(t) for t in (selection.get('themes') or [])[:3]) or ('预期差候选' if label == 'EGC45_ON' else '竞价候选' if label in ('BEAR_ICE', 'AUCTION_ON') and name.startswith(('c6_', 'v1_', 'dt_')) else '板块未知')
            picks = selection.get('picks')
            count = f'({len(picks)}股)' if isinstance(picks, (list, tuple)) else ''
            chain = f'{prefix} → {themes}{count}'
            if (pct > 0 and not label.startswith('UNIFIED_') and label != 'DRAIN_EXIT'
                    and selection.get('picks') == []
                    and not any(t.get('side') == 'BUY' for t in (rec.get('execution') or {}).get('trades', []))
                    and not marks.get(name, {}).get('positions')):
                pct = 0
                chain = f'{prefix} → 无候选(空仓观望)'
        import re
        chain = re.sub(r'(?<!\d)\d{6}(?!\d)', '', chain)
        nav = marks.get(name, {}).get('nav')
        nav = float(nav) if isinstance(nav, (int, float)) else None
        strategies.append({'name': name, 'display_name': _display_name(name), 'exposure_pct': pct, 'derivation': chain,
                           'nav': nav, 'ret_pct': (nav - 1) * 100 if nav is not None else None,
                           'positions': _positions(marks[name].get('positions', []), marks[name].get('stock_names', {})) if name in marks else None})
    return {'trade_date': str(trade_date), 'macro': macro, 'strategies': strategies}


def _summary_lines(payload):
    lines = []
    macro = payload['macro']
    if macro:
        ret = macro.get('mkt_ew_ret')
        ret = ret * 100 if isinstance(ret, (int, float)) else None
        lines.append(f"明日宏观 B1：{macro.get('macro_state') or '未知'}（全市场 {_num(ret, '%', True)}｜指数 {_num(macro.get('mkt_ew_idx'), digits=4)} vs MA20 {_num(macro.get('mkt_ma20'), digits=4)}｜站上MA20 {_num(macro.get('above_ma20_pct'), '%')}）")
    for i, item in enumerate(payload['strategies']):
        branch = '└──' if i == len(payload['strategies']) - 1 else '├──'
        exposure = f"{item['exposure_pct']}%" if item['exposure_pct'] is not None else '未知'
        nav = _num(item['nav'], digits=4)
        ret = _num(item['ret_pct'], '%', True)
        lines.append(f"{branch} {STRATEGY_DISPLAY_NAMES[item['name']] if item['name'] in (*ROUTER_PORTFOLIO_NAMES, 'unified_ab50_dtcool0') else item['name']} ｜ 仓位 {exposure} ｜ 推导：{item['derivation']} ｜ NAV {nav} ({ret})")
    return lines


def render_daily_summary_md(trade_date, intraday_decisions=None, eod_marks=None, macro_record=None):
    payload = build_daily_summary_payload(trade_date, intraday_decisions, eod_marks, macro_record)
    result = '\n'.join([f'# {trade_date} 多策略推导线与仓位', '', *_summary_lines(payload), ''])
    return result.replace('未知', '未提供') if any(item['name'] in ROUTER_PORTFOLIO_NAMES for item in payload['strategies']) else result


def _eod_subject(trade_date, first_name, nav, ret_pct, macro_record=None, prefix=None):
    short = _short_name(first_name)
    macro = (macro_record or {}).get('macro_state')
    macro_tag = {'BULL': '明日牛市', 'BEAR': '明日熊市'}.get(macro, macro)
    subject = f"【盘后策略】{macro_tag + ' · ' if macro_tag else ''}{short}净值{_num(nav, digits=4)}({_num(ret_pct, '%', True)})"
    return f'{prefix} {subject}' if prefix else subject


def _eod_macro_card(macro_record):
    if not macro_record:
        return ''
    m_state = macro_record.get('macro_state', '未知')
    m_ret = macro_record.get('mkt_ew_ret') * 100 if isinstance(macro_record.get('mkt_ew_ret'), (int, float)) else None
    return _kpis([('明日宏观', m_state, '#DC2626' if m_state == 'BULL' else '#059669'),
                  ('全市场等权', _num(m_ret, '%', True), _color(m_ret)),
                  ('指数 vs MA20', _num(macro_record.get('mkt_ew_idx'), digits=4) + ' / ' + _num(macro_record.get('mkt_ma20'), digits=4), '#0F172A'),
                  ('站上MA20', _num(macro_record.get('above_ma20_pct'), '%'), '#0F172A')])


def _legacy_eod_shadow_email(trade_date, marks, *, recipients, subject_prefix=None, intraday_decisions=None, macro_record=None):
    records = _by_name(marks)
    first = 'unified_ab50_dtcool0' if 'unified_ab50_dtcool0' in records else next(iter(records))
    nav = records[first]['nav']
    subject = _eod_subject(trade_date, first, nav, (nav - 1) * 100, macro_record, subject_prefix)
    lines, cards = [f'影子策略复盘 {trade_date}'], []
    if macro_record:
        m_state = macro_record.get('macro_state', '未知')
        m_ret = macro_record.get('mkt_ew_ret') * 100 if isinstance(macro_record.get('mkt_ew_ret'), (int, float)) else None
        lines.append(f"明日宏观状态={m_state} | 全市场等权={_num(m_ret, '%', True)} | 指数={_num(macro_record.get('mkt_ew_idx'), digits=4)} vs MA20={_num(macro_record.get('mkt_ma20'), digits=4)} | 站上MA20={_num(macro_record.get('above_ma20_pct'), '%')}")
    for name in sorted(records, key=lambda n: n != 'unified_ab50_dtcool0'):
        mark = records[name]
        positions = _positions(mark.get('positions', []), mark.get('stock_names', {}))
        ret = (mark['nav'] - 1) * 100
        cname = _display_name(name)
        short = _short_name(name)
        lines.append(f"\n{cname}: NAV={mark['nav']:.4f} 累计收益%={ret:+.2f} MDD%={mark['max_drawdown']*100:.2f} 现金={mark['cash']:.2f} 持仓市值={mark['equity']-mark['cash']:.2f}")
        lines.append('持仓：' + positions)
        cards.append(_eod_row(name, mark, '未知', positions))
    header = _compact_header('18:10', trade_date, len(records), '盘后复盘', count_label=f'{len(records)}策略')
    footer = _footer('只读影子验证，不构成交易指令')
    return _message(subject, lines, recipients, _compact_page(header + _eod_macro_card(macro_record) + ''.join(cards) + footer))


def build_eod_shadow_email(trade_date, marks, *, recipients, subject_prefix=None, intraday_decisions=None, macro_record=None, shadow_dir=None):
    from .market_history import read_preopen_market_history_artifact
    artifact = read_preopen_market_history_artifact(shadow_dir, trade_date) if shadow_dir else None
    decision_records = _by_name(intraday_decisions or {})
    recap_artifact = artifact
    if isinstance(artifact, dict):
        symbol_names = dict(artifact.get('symbol_names') or {})
        for record in (*_by_name(marks).values(), *decision_records.values()):
            for symbol, stock_name in (record.get('stock_names') or {}).items():
                if stock_name and not symbol_names.get(symbol):
                    symbol_names[symbol] = stock_name
        recap_artifact = {**artifact, 'symbol_names': symbol_names}
        if 'dt_s3_seat_follow' not in decision_records:
            recap_artifact['dt_seat_tags'] = {}
    recap = _preopen_summary(recap_artifact, decision_records)
    watch = next((r.get('eod_tld_watch') for r in _by_name(marks).values() if r.get('eod_tld_watch')), None)
    lkl_watch = next ( (r.get('eod_lkl_watch') for r in _by_name(marks).values() if r.get('eod_lkl_watch')), None)
    if not watch and not lkl_watch and not intraday_decisions and not recap and not (set(_by_name(marks)) & set(ROUTER_PORTFOLIO_NAMES)):
        return _legacy_eod_shadow_email(trade_date, marks, recipients=recipients, subject_prefix=subject_prefix, macro_record=macro_record)
    payload = build_daily_summary_payload(trade_date, intraday_decisions, marks, macro_record)
    lines = _summary_lines(payload)
    first = next((item for name in ('router_v2_0_sharp', 'unified_ab50_dtcool0') for item in payload['strategies'] if item['name'] == name), payload['strategies'][0])
    subject = _eod_subject(trade_date, first['name'], first['nav'], first['ret_pct'], macro_record, subject_prefix)
    by_name_marks = _by_name(marks)
    deriv_by_name = {item['name']: item for item in payload['strategies']}
    cards = []
    if lkl_watch:
        ctx = lkl_watch['lkl_meta']
        items = [f"当前最高 {ctx.get('mkt_max_lb_t1')} 板，上一任断板总龙 {ctx.get('last_brk4_name') or '无'} {ctx.get('last_brk4_peak_lb') or '未知'} 板，高度状态 { _lkl_bucket(ctx.get('height_vs_brk4_bucket')) }；近十日涨幅超八成 {ctx.get('mkt_ge80_10d_cnt_t1')} 家"]
        count = ctx.get('mkt_ge80_10d_cnt_t1')
        items.append('换代真龙明日门控：' + ('开启' if ctx.get('height_vs_brk4_bucket') in ('EQUAL_PREV', 'ABOVE_PREV', 'NO_PRIOR') else '关闭'))
        items.append('首断反核明日门控：' + ('开启' if isinstance(count, int) and not isinstance(count, bool) and 0 <= count <= 2 else '关闭'))
        items.append('创业板首板破局明日门控：' + ('开启' if ctx.get('height_vs_brk4_bucket') == 'ABOVE_PREV' else '关闭'))
        cyb = ctx.get('cyb_1b_pre') or []
        items.append('创业板20cm首板观察：共 ' + str(len(cyb)) + ' 家（前5：' + ('、'.join(str(c['name']) + ' ' + c['symbol'] for c in cyb[:5]) or '无') + '）')
        for key, label in (('space_pre', '换代真龙'), ('break_pre', '高标首断反核')):
            items.append(label + '观察：' + ('、'.join(str(c['name']) + ' ' + c['symbol'] for c in ctx.get(key, [])) or '无'))
        items.extend(row['symbol'] + (' 今日收盘封板，明日继续格局' if row['sealed'] is True else ' 今日未封板或行情缺失，明日09:45卖出旧仓') for row in lkl_watch.get('space_held_status', []))
        lines.extend(['龙空龙明日关注', *items])
        cards.append(_section('龙空龙明日关注', '<br>'.join(_esc(item) for item in items)))
    if watch:
        count = watch['next_kline_pre_pool_count']
        if watch['next_trauma_state'] == 'OFF':
            event = watch.get('last_event') or {}
            text = f"【明日屠龙刀休战】创伤熔断休眠中（上次大面 {event.get('exit_date', '未知')}），明早 09:24 静默观察不发信，待后台影子重新打出 ≥+5% 造神票自动重启；明日裸K预筛池 {count} 只"
        elif count <= 30:
            text = f'【明日关注屠龙刀】明日裸K预筛池 {count} 只（≤30稀缺区，凌晨02:00 DDE过滤后将更精简），创伤状态正常，明早 09:24 自动开启买点推送'
        else:
            text = f'【明日屠龙刀待定/偏挤】明日裸K预筛池 {count} 只（>30），凌晨02:00 DDE过滤后若仍 >30 将自动休战免打扰，若 ≤30 则自动开启 09:24 推送'
        lines.extend(['明日屠龙刀预警', text])
        cards.append(f'<div style="background:#FFF7ED;padding:14px;margin:8px 0"><strong>明日屠龙刀预警</strong><br>{_esc(text)}</div>')
    for name, mark in sorted(by_name_marks.items(), key=lambda pair: (pair[0] != 'router_v2_0_sharp', pair[0] != 'unified_ab50_dtcool0')):
        item = deriv_by_name.get(name, {})
        short = _short_name(name)
        ret = item.get('ret_pct')
        positions = _positions(mark.get('positions', []), mark.get('stock_names', {}))
        deriv = item.get('derivation') or '未知'
        cards.append(_eod_row(name, mark, deriv, positions))
    if recap:
        lines.extend(['盘前监管与龙虎榜复盘摘要' if 'dt_s3_seat_follow' in decision_records else '盘前监管复盘摘要', *recap])
    recap_html = _compact_warning(recap_artifact) if recap_artifact else ''
    header = _compact_header('18:10', trade_date, len(by_name_marks), '多策略推导线与仓位', count_label=f'{len(by_name_marks)}策略')
    footer = _footer('只读影子验证，不构成交易指令')
    markup = _compact_page(header + _eod_macro_card(macro_record) + ''.join(cards) + recap_html + footer)
    if set(by_name_marks) & set(ROUTER_PORTFOLIO_NAMES):
        lines = [line.replace('未知', '未提供') for line in lines]
        markup = markup.replace('未知', '未提供')
    if 'cyb_20cm_space_1b' in by_name_marks or 'cyb_20cm_space_1b' in decision_records:
        lines = [_cyb_mail_text(line) for line in lines]
        markup = _cyb_mail_text(markup)
    return _message(subject, lines, recipients, markup)


class _LocalMailState:
    """Atomic, expiring mail claims without accessing Redis."""
    def __init__(self):
        root = Path(os.environ.get('CORE_DATA_ROOT', '/home/exedev/core-data')).expanduser() / 'shadow_mail'
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / 'delivery.sqlite3'
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS claims (key TEXT PRIMARY KEY, value TEXT, expires REAL)')

    def get(self, key):
        with sqlite3.connect(self.path) as db:
            row = db.execute('SELECT value FROM claims WHERE key=? AND expires>?', (key, time.time())).fetchone()
            return row[0] if row else None

    def claim(self, key, value, ttl_seconds):
        with sqlite3.connect(self.path) as db:
            db.execute('DELETE FROM claims WHERE key=? AND expires<=?', (key, time.time()))
            inserted = db.execute('INSERT OR IGNORE INTO claims VALUES (?, ?, ?)', (key, value, time.time()+ttl_seconds)).rowcount == 1
            if not inserted and db.execute('SELECT value FROM claims WHERE key=?', (key,)).fetchone()[0] != 'sent':
                raise RuntimeError('email delivery already in progress; retry later')
            return inserted

    def set(self, key, value, ttl_seconds):
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT OR REPLACE INTO claims VALUES (?, ?, ?)', (key, value, time.time()+ttl_seconds))

    def delete(self, key):
        with sqlite3.connect(self.path) as db:
            db.execute('DELETE FROM claims WHERE key=?', (key,))


def send_shadow_email(msg, *, smtp_config_path=None, dry_run=False):
    headers = [str(msg[k]) for k in ('To', 'Cc', 'Bcc') if msg.get(k)]
    recipients = [addr.lower() for _, addr in getaddresses(headers)]
    if not recipients or any(addr != RECIPIENT for addr in recipients) or msg.get('Cc') or msg.get('Bcc'):
        raise ValueError('shadow email recipient policy rejected message')
    cfg = report_mailer.load_smtp_config(smtp_config_path)
    msg['From'] = cfg.from_addr
    receipt = report_mailer.send_message(cfg, msg, dry_run=dry_run, state=_LocalMailState())
    if not dry_run and receipt.status not in ('sent', 'skipped'):
        raise RuntimeError(f'email delivery incomplete: {receipt.status}')
    return receipt


def _lkl_bucket(bucket):
    return {'BELOW_PREV': '高度受压', 'EQUAL_PREV': '高度持平', 'ABOVE_PREV': '高度突破', 'NO_PRIOR': '无前任断板总龙'}.get(bucket, '未知')


def build_lkl_0924_email(trade_date, payload, *, recipients, subject_prefix=None):
    pillars = payload.get('pillars') or {}
    labels = (('lkl_space_dragon', '换代真龙'), ('lkl_first_break_rebound', '首断反核'), ('cyb_20cm_space_1b', '创业板首板破局'))
    active = [(key, label, pillars.get(key) or {}) for key, label in labels if (pillars.get(key) or {}).get('enabled')]
    headline = [label + '：' + '、'.join(c.get('name', '') for c in (pillar.get('evidence') or [])[:1]) for _, label, pillar in active if pillar.get('picks')]
    subject = _subject('【09:24 龙头与创业板竞价】' + (' | '.join(headline) or '持仓提醒'), {}, subject_prefix)
    ctx = payload.get('lkl_meta') or {}
    lines = [subject]
    cards = []
    for key, label, pillar in active:
        gate = '开启' if pillar.get('gate_open') else '关闭'
        detail = (f"最高 {ctx.get('mkt_max_lb_t1', '未知')} 板；上一任断板总龙 {ctx.get('last_brk4_name') or '无'} {ctx.get('last_brk4_peak_lb') or '未知'} 板；{_lkl_bucket(ctx.get('height_vs_brk4_bucket'))}" if key == labels[0][0] else f"最高 {ctx.get('mkt_max_lb_t1', '未知')} 板；上一任断板总龙 {ctx.get('last_brk4_name') or '无'} {ctx.get('last_brk4_peak_lb') or '未知'} 板；需严格突破上任总龙高度方开启" if key == labels[2][0] else f"全市场近十日涨幅超八成 {ctx.get('mkt_ge80_10d_cnt_t1', '未知')} 家，最多允许 2 家")
        section = [f'{label}门控：{gate}；{detail}']
        discipline = ('收盘涨停格局持有，首次断板次日 09:45 卖出。' if key == labels[0][0]
                      else '次日 09:45 卖出落袋。')
        if key == labels[2][0]:
            section.append('操作纪律：09:24:20~09:25:00 挂限价单集合竞价买入（上限09:24价×1.03且不超涨停价，最多2只各占50%仓位）；次日 09:45 卖出落袋。')
        else:
            section.append('操作纪律：09:24:20~09:25:00 挂涨停价限价单扫盘集合竞价买入（按09:25开盘价成交，一字封死不追）；' + discipline)
        if key == labels[0][0]:
            section.extend(row['symbol'] + ' ' + row['text'] for row in payload.get('space_held_status', []))
        for c in pillar.get('evidence') or []:
            amount = c.get('match_amt_24_wan')
            warning = '（竞价偏薄注意滑点）' if isinstance(amount, (int, float)) and amount < 100 else ''
            boards = (f"昨日连板 {c.get('lb_t1')} 板" + ('·独苗最高板' if c.get('is_sole_top_t1') else '')
                      if key == labels[0][0] else '昨日创业板20cm首板' if key == labels[2][0] else f"前日连板 {c.get('lb_t2')} 板（昨日首断）")
            ret = c.get('ret_10d_t1')
            if key != labels[2][0] and isinstance(ret, (int, float)) and not isinstance(ret, bool) and ret >= 85:
                warning += f'【严重异动红线预警：近十日已涨{ret:.1f}%，今日大涨易触及十日翻倍监管红线，请警惕次日剧震或停牌】'
            primary = c.get('rank') in ((1, 2) if key == labels[2][0] else (1,))
            section.append(f"{'主选' if primary else '备选'} {c.get('name')} {c.get('symbol')}；09:24现价 {_num(c.get('px_24'))}；建议竞价上限价 {_num(c.get('limit_order_px'))}；涨幅 {_num(c.get('chg_24'), '%', True)}；09:20→09:24变化 {_num(c.get('d_chg_20_24'), '%', True)}；{boards}；昨日成交额 {_num(c.get('amt_t1_yi'), '亿元')}；09:24匹配额 {_num(amount, '万')}{warning}")
        lines.extend(section)
        banner = f'<div style="background:#FFF7ED;color:#B45309;padding:10px;font-size:16px;font-weight:700">{_esc(section[1])}</div>'
        cards.append(_section(label, banner + '<br>'.join(_esc(x) for x in section)))
    if len(lines) > 1 and '双柱物理' in lines[1]:
        cards.insert(0, _card(_esc(lines[1])))
    return _message(subject, lines, recipients, _compact_page(''.join(cards)))
