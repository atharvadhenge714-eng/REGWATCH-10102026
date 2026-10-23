import json
import re
from typing import Optional, List, Dict, Any
from services.ai_service import run_llm_completion
from services.db_service import get_saved_profile_by_id, get_company_scan_history

def _trim(val: Any, max_len: int = 250) -> str:
    """Trim strings safely to avoid oversized LLM prompts."""
    if val is None:
        return ""
    s = str(val).strip()
    if len(s) > max_len:
        return s[:max_len] + "..."
    return s

def _normalize_key(regulation: str, title: str) -> str:
    """Normalize regulation + title for gap matching between scans."""
    reg = (regulation or "").lower().strip()
    tit = (title or "").lower().strip()
    # Normalize extra whitespaces
    reg = re.sub(r'\s+', ' ', reg)
    tit = re.sub(r'\s+', ' ', tit)
    return f"{reg} ::: {tit}"

def build_single_scan_context(profile: dict, focus_gap_id: Optional[str] = None) -> str:
    """Build compact context for a single scan, highlighting focus_gap_id if provided."""
    company_name = profile.get("company_name", "Unknown")
    profile_id = profile.get("profile_id", "Unknown")
    country = profile.get("primary_country", "India")
    score = profile.get("compliance_score", "N/A")
    created_at = profile.get("created_at", "Unknown")
    
    comp_results = profile.get("compliance_results", {}) or {}
    gaps = comp_results.get("gaps", []) or []
    
    action_results = profile.get("action_results", {}) or {}
    actions = action_results.get("actions", []) or []
    
    sections = []
    
    # If a specific gap was focused, place its complete details at the very top
    if focus_gap_id:
        target_gap = None
        for i, g in enumerate(gaps):
            gid = g.get("gap_id") or g.get("id") or f"GAP-{str(i+1).padStart(3, '0')}" if hasattr(str(i+1), 'padStart') else f"GAP-{i+1:03d}"
            if str(gid).strip().upper() == str(focus_gap_id).strip().upper():
                target_gap = (gid, g)
                break
        
        if target_gap:
            gid, g = target_gap
            # Find related action ticket if any
            related_ticket = None
            for act in actions:
                # Match by ticket_id or title/keyword similarity
                act_text = f"{act.get('ticket_id', '')} {act.get('title', '')} {act.get('action_required', '')}".lower()
                gap_text = f"{g.get('title', '')} {g.get('gap', '')} {g.get('gap_description', '')}".lower()
                if any(w in act_text for w in gap_text.split() if len(w) > 4):
                    related_ticket = act
                    break
            
            sections.append(f"""=== FOCUS GAP DETAILS (HIGH PRIORITY) ===
Gap ID: {gid}
Title: {_trim(g.get('title') or g.get('gap') or g.get('description'), 250)}
Regulation: {_trim(g.get('regulation') or g.get('source_regulation'), 250)}
Domain: {_trim(g.get('domain') or g.get('category'), 100)}
Severity: {(g.get('severity') or g.get('risk_level') or 'MEDIUM').upper()}
Jurisdiction: {_trim(g.get('jurisdiction') or g.get('country') or country, 100)}
Obligation: {_trim(g.get('obligation') or g.get('description'), 400)}
Gap Description: {_trim(g.get('gap_description') or g.get('current_state'), 400)}
Remediation: {_trim(g.get('remediation') or g.get('action') or g.get('recommended_action'), 400)}
Deadline: {_trim(g.get('deadline') or g.get('effective_date') or g.get('due_date'), 100)}
Penalty Exposure: {_trim(g.get('penalty_exposure'), 250)}
Related Action Ticket: {json.dumps(related_ticket) if related_ticket else 'None explicitly mapped'}
=========================================""")

    # General Scan Summary
    sections.append(f"""CURRENT SCAN CONTEXT:
Scan ID: {profile_id}
Company: {company_name} ({country})
Date: {created_at}
Compliance Score: {score}%
Total Gaps: {len(gaps)}""")

    # Compact listing of all gaps
    if gaps:
        gap_lines = []
        for i, g in enumerate(gaps[:15]):
            gid = g.get("gap_id") or g.get("id") or f"GAP-{i+1:03d}"
            title = _trim(g.get("title") or g.get("gap") or g.get("description"), 120)
            reg = _trim(g.get("regulation") or g.get("source_regulation"), 80)
            sev = (g.get("severity") or g.get("risk_level") or "MEDIUM").upper()
            gap_lines.append(f"- [{gid}] ({sev}) {title} | Reg: {reg}")
        sections.append("Identified Gaps Summary:\n" + "\n".join(gap_lines))

    return "\n\n".join(sections)

def build_history_context(company_name: str) -> Dict[str, Any]:
    """Build multi-scan comparison and trend context across all scans of a company."""
    all_scans = get_company_scan_history(company_name) or []
    # Limit to 6 most recent scans (newest first)
    scans = all_scans[:6]
    
    compared_scan_ids = [s.get("profile_id", "Unknown") for s in scans]
    
    if not scans:
        return {
            "context_text": f"No historical scans found for '{company_name}'.",
            "compared_scans": []
        }
        
    if len(scans) == 1:
        single = scans[0]
        pid = single.get("profile_id", "Unknown")
        date_str = single.get("created_at", "Unknown")
        score = single.get("compliance_score", single.get("risk_results", {}).get("exposure", {}).get("risk_score", "N/A"))
        gaps_count = len(single.get("compliance_results", {}).get("gaps", []) or [])
        return {
            "context_text": f"""COMPANY SCAN HISTORY FOR: {company_name}
Only 1 scan exists in database:
- Scan {pid} ({date_str}): Score {score}%, {gaps_count} gaps.
NOTE: There is only one scan, so there is nothing to compare yet.""",
            "compared_scans": compared_scan_ids
        }

    # Multiple scans: compile history summary
    history_lines = [f"COMPANY SCAN HISTORY FOR: {company_name} (Newest to Oldest, {len(scans)} scans):"]
    
    for s in scans:
        pid = s.get("profile_id", "Unknown")
        created = s.get("created_at", "Unknown")
        exposure = s.get("risk_results", {}).get("exposure", {}) or {}
        score = s.get("compliance_score", exposure.get("risk_score", "N/A"))
        sev_level = exposure.get("severity_level", "MEDIUM")
        gaps = s.get("compliance_results", {}).get("gaps", []) or []
        
        history_lines.append(f"\n[SCAN {pid}] Date: {created} | Score: {score}% | Risk Severity: {sev_level} | Gaps: {len(gaps)}")
        for i, g in enumerate(gaps[:8]):
            gid = g.get("gap_id") or g.get("id") or f"GAP-{i+1:03d}"
            title = _trim(g.get("title") or g.get("gap") or g.get("description"), 90)
            reg = _trim(g.get("regulation") or g.get("source_regulation"), 70)
            gsev = (g.get("severity") or g.get("risk_level") or "MEDIUM").upper()
            dom = _trim(g.get("domain") or g.get("category"), 40)
            history_lines.append(f"  * {gid} [{gsev}] {title} (Domain: {dom}, Reg: {reg})")

    # Compute deterministic Python changes between the latest 2 scans (newest=scans[0], previous=scans[1])
    s_curr = scans[0]
    s_prev = scans[1]
    
    score_curr = s_curr.get("compliance_score", s_curr.get("risk_results", {}).get("exposure", {}).get("risk_score", 0)) or 0
    score_prev = s_prev.get("compliance_score", s_prev.get("risk_results", {}).get("exposure", {}).get("risk_score", 0)) or 0
    score_delta = score_curr - score_prev
    score_delta_sign = f"+{score_delta}%" if score_delta > 0 else f"{score_delta}%"
    
    gaps_curr = s_curr.get("compliance_results", {}).get("gaps", []) or []
    gaps_prev = s_prev.get("compliance_results", {}).get("gaps", []) or []
    
    # Index gaps by normalized regulation + title
    curr_map = {}
    for g in gaps_curr:
        key = _normalize_key(g.get("regulation") or g.get("source_regulation", ""), g.get("title") or g.get("gap") or g.get("description", ""))
        curr_map[key] = g
        
    prev_map = {}
    for g in gaps_prev:
        key = _normalize_key(g.get("regulation") or g.get("source_regulation", ""), g.get("title") or g.get("gap") or g.get("description", ""))
        prev_map[key] = g
        
    new_gaps = []
    disappeared_gaps = []
    severity_changed_gaps = []
    
    for k, g in curr_map.items():
        if k not in prev_map:
            new_gaps.append(g)
        else:
            prev_g = prev_map[k]
            sev_c = (g.get("severity") or g.get("risk_level") or "MEDIUM").upper()
            sev_p = (prev_g.get("severity") or prev_g.get("risk_level") or "MEDIUM").upper()
            if sev_c != sev_p:
                severity_changed_gaps.append((g, sev_p, sev_c))
                
    for k, g in prev_map.items():
        if k not in curr_map:
            disappeared_gaps.append(g)

    diff_lines = [
        f"\n=== CHANGES SINCE PREVIOUS SCAN ({s_prev.get('profile_id')} -> {s_curr.get('profile_id')}) ===",
        f"Score Delta: {score_prev}% -> {score_curr}% (Change: {score_delta_sign})"
    ]
    
    if new_gaps:
        diff_lines.append(f"New Gaps in {s_curr.get('profile_id')} ({len(new_gaps)}):")
        for g in new_gaps:
            diff_lines.append(f"  + [{g.get('severity','MEDIUM').upper()}] {g.get('title') or g.get('gap') or g.get('description')}")
    else:
        diff_lines.append("New Gaps: None")

    if disappeared_gaps:
        diff_lines.append(f"Fixed / Disappeared Gaps since {s_prev.get('profile_id')} ({len(disappeared_gaps)}):")
        for g in disappeared_gaps:
            diff_lines.append(f"  - [Fixed] {g.get('title') or g.get('gap') or g.get('description')}")
    else:
        diff_lines.append("Fixed / Disappeared Gaps: None")

    if severity_changed_gaps:
        diff_lines.append(f"Severity Changes ({len(severity_changed_gaps)}):")
        for g, old_s, new_s in severity_changed_gaps:
            diff_lines.append(f"  * {g.get('title') or g.get('gap') or g.get('description')}: {old_s} -> {new_s}")
    else:
        diff_lines.append("Severity Changes: None")
        
    diff_lines.append("==================================================")
    
    context_text = "\n".join(history_lines) + "\n" + "\n".join(diff_lines)
    return {
        "context_text": context_text,
        "compared_scans": compared_scan_ids
    }

def answer_question(
    question: str,
    profile_id: Optional[str] = None,
    scope: str = "scan",
    focus_gap_id: Optional[str] = None
) -> Dict[str, Any]:
    """Answer a regulatory compliance question using single scan or cross-scan history context."""
    compared_scans = []
    context_text = ""
    
    if profile_id:
        profile = get_saved_profile_by_id(profile_id)
        if profile:
            if scope == "company":
                company_name = profile.get("company_name", "")
                hist_data = build_history_context(company_name)
                context_text = hist_data["context_text"]
                compared_scans = hist_data["compared_scans"]
            else:
                context_text = build_single_scan_context(profile, focus_gap_id=focus_gap_id)
                compared_scans = [profile.get("profile_id", profile_id)]
        else:
            context_text = f"Scan record for ID '{profile_id}' not found in database."

    # Construct system prompt based on scope
    formatting_rule = (
        "FORMATTING INSTRUCTIONS:\n"
        "- Write in clean, professional plain text with natural paragraphs and sentences.\n"
        "- Do NOT use markdown symbols like double asterisks (**bold**), raw hashes (### Heading), or backticks in every line.\n"
        "- For sections or key points, write clean capitalized titles (e.g. 'Overview:', 'Key Risk:', 'Recommended Actions:') followed by standard sentences.\n"
        "- Use standard bullet points ('• ') or numbered lists ('1. ', '2. ') without wrapping terms in asterisks."
    )

    if scope == "company":
        system_prompt = (
            "You are RegWatch AI, an elite regulatory intelligence and compliance assistant. "
            "You are answering a trend or history question across multiple scans of a company.\n"
            "CRITICAL INSTRUCTIONS:\n"
            "1. Answer trend questions ONLY from the scan history and 'CHANGES SINCE PREVIOUS SCAN' provided.\n"
            "2. If only one scan exists, explicitly state that there is only one scan and nothing to compare yet.\n"
            "3. Always name the specific scan IDs (e.g. RW-2026-0010) and dates you compare.\n"
            "4. Be direct, authoritative, and concise.\n\n"
            f"{formatting_rule}"
        )
    else:
        system_prompt = (
            "You are RegWatch AI, an elite regulatory intelligence and compliance assistant for fintech and banking. "
            "You provide clear, actionable, and legally sound advice on RBI regulations, compliance gaps, and remediation. "
            "When a focus gap is provided, address its root cause, why it matters, statutory penalty risks, and exact remediation steps directly and thoroughly.\n\n"
            f"{formatting_rule}"
        )

    user_prompt = f"""CONTEXT:
{context_text if context_text else 'No specific scan context provided.'}

USER QUESTION:
{question}

Provide a well-structured, clear, professional response in clean sentences without markdown asterisks or hashes:"""

    answer = run_llm_completion(user_prompt, system_prompt=system_prompt, temperature=0.2)
    if not answer:
        answer = "I was unable to analyze this question with the AI models at this moment. Please check your Groq API configuration or try again shortly."

    return {
        "answer": answer,
        "compared_scans": compared_scans,
        "scope": scope
    }
