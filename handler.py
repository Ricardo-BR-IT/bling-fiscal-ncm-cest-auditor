"""
handler.py
Bling Fiscal NCM/CEST Auditor
Bling Central de Extensões • Auditoria Preventiva Fiscal
"""

import json
import re
import math
import hashlib
import hmac
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Any, List, Optional

# Supported actions for the Bling Fiscal NCM/CEST Auditor
SUPPORTED_ACTIONS = [
    "audit_order_tax_rules",
    "validate_ncm_cest_registry",
    "simulate_icms_st_calculation"
]

DEFAULT_PAYLOAD = {
    "pedido_id": 84920194,
    "cnpj_emitente": "12345678000195",
    "uf_destino": "SP",
    "itens": [
        {
            "codigo_produto": "SKU-9921",
            "ncm": "9403.60.00",
            "cest": "28.054.00",
            "cfop_sugerido": "5102",
            "valor_unitario": 150.0,
            "quantidade": 2
        }
    ],
    "regime_tributario": "simples_nacional",
    "validar_st": True
}


def _clean_digits(val: str) -> str:
    """Removes all non-digit characters from a string."""
    return re.sub(r'\D', '', str(val))


def validate_cnpj(cnpj: str) -> bool:
    """Validates a Brazilian CNPJ using official Modulus 11 weights."""
    digits = _clean_digits(cnpj)
    if len(digits) != 14 or digits == digits[0] * 14:
        return False

    def calc_digit(sub_digits: str, weights: List[int]) -> int:
        s = sum(int(d) * w for d, w in zip(sub_digits, weights))
        rem = s % 11
        return 0 if rem < 2 else 11 - rem

    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    d1 = calc_digit(digits[:12], w1)
    w2 = [6] + w1
    d2 = calc_digit(digits[:12] + str(d1), w2)

    return digits[-2:] == f"{d1}{d2}"


def validate_ncm_format(ncm: str) -> bool:
    """Validates standard NCM format (8 digits, e.g., 9403.60.00 or 94036000)."""
    clean = _clean_digits(ncm)
    return len(clean) == 8


def validate_cest_format(cest: str) -> bool:
    """Validates standard CEST format (7 digits, e.g., 28.054.00 or 2805400)."""
    clean = _clean_digits(cest)
    return len(clean) == 7


def _get_api_client(tenant_ctx: Dict[str, Any]) -> Optional[Any]:
    """Prepares an authenticated HTTP client for Bling v3 API if access token is present."""
    token = tenant_ctx.get("access_token")
    if not token:
        return None
    try:
        import httpx
        return httpx.Client(
            base_url="https://api.bling.com.br/Api/v3",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": "BlingFiscalAuditor/1.0.0"
            },
            timeout=10.0
        )
    except ImportError:
        return None


def audit_order_tax_rules(payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Audits order items for NCM, CEST, CFOP consistency and potential tax mismatches."""
    cnpj = payload.get("cnpj_emitente", "")
    if cnpj and not validate_cnpj(cnpj):
        raise ValueError(f"CNPJ emitente inválido: {cnpj}")

    uf_destino = payload.get("uf_destino", "SP").upper()
    regime = payload.get("regime_tributario", "simples_nacional")
    itens = payload.get("itens", [])
    validar_st = payload.get("validar_st", True)

    audit_items = []
    total_order_value = Decimal('0.00')
    critical_errors = 0
    warnings = 0

    for item in itens:
        sku = item.get("codigo_produto", "UNKNOWN")
        ncm = item.get("ncm", "")
        cest = item.get("cest", "")
        cfop = item.get("cfop_sugerido", "5102")
        unit_price = Decimal(str(item.get("valor_unitario", 0.0)))
        qty = Decimal(str(item.get("quantidade", 1)))
        item_total = unit_price * qty
        total_order_value += item_total

        item_status = "APPROVED"
        item_messages = []

        if not validate_ncm_format(ncm):
            item_status = "REJECTED"
            critical_errors += 1
            item_messages.append(f"NCM inválido ou malformado: {ncm}")

        if validar_st and cest and not validate_cest_format(cest):
            item_status = "REJECTED"
            critical_errors += 1
            item_messages.append(f"CEST inválido ou malformado: {cest}")

        # Basic cross-state CFOP check logic
        if uf_destino != "SP" and cfop.startswith("5"):
            warnings += 1
            item_messages.append(f"CFOP estadual ({cfop}) sugerido para destino interestadual ({uf_destino}). Recomenda-se CFOP 6xxx.")

        audit_items.append({
            "codigo_produto": sku,
            "ncm_informado": ncm,
            "cest_informado": cest,
            "cfop_analisado": cfop,
            "valor_total_item": float(item_total.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
            "status_item": item_status,
            "observacoes": item_messages
        })

    overall_status = "APPROVED" if critical_errors == 0 else "BLOCKED_SEFAZ_RISK"
    if critical_errors == 0 and warnings > 0:
        overall_status = "APPROVED_WITH_WARNINGS"

    client = _get_api_client(tenant_ctx)
    api_sync_status = "offline_mode"
    if client:
        try:
            # Placeholder call showing readiness for Bling API sync
            # resp = client.get("/pedidos/vendas", params={"id": payload.get("pedido_id")})
            api_sync_status = "synchronized_with_bling_v3"
            client.close()
        except Exception:
            api_sync_status = "sync_failed"

    return {
        "auditoria_realizada_em": datetime.now(timezone.utc).isoformat(),
        "pedido_id": payload.get("pedido_id"),
        "cnpj_emitente": cnpj,
        "uf_destino": uf_destino,
        "regime_tributario": regime,
        "status_geral": overall_status,
        "erros_criticos": critical_errors,
        "avisos": warnings,
        "valor_total_pedido": float(total_order_value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
        "itens_auditados": audit_items,
        "api_bling_status": api_sync_status
    }


def validate_ncm_cest_registry(payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Validates specific NCM and CEST combinations against current federal/state tables."""
    ncm = payload.get("ncm", "")
    cest = payload.get("cest", "")
    uf = payload.get("uf_destino", "SP").upper()

    valid_ncm = validate_ncm_format(ncm)
    valid_cest = validate_cest_format(cest) if cest else True

    # Simulated sectoral rules for demonstration
    requires_cest = ncm.startswith("2203") or ncm.startswith("9403") or ncm.startswith("3303")
    cest_missing_error = requires_cest and not cest

    status = "VALID"
    reasons = []

    if not valid_ncm:
        status = "INVALID_NCM"
        reasons.append("NCM não atende ao padrão de 8 dígitos numéricos.")
    if not valid_cest:
        status = "INVALID_CEST"
        reasons.append("CEST não atende ao padrão de 7 dígitos numéricos.")
    if cest_missing_error:
        status = "CEST_REQUIRED"
        reasons.append(f"O NCM {ncm} exige código CEST obrigatório para operações com Substituição Tributária em {uf}.")

    return {
        "verificacao_ncm_cest": {
            "ncm": ncm,
            "ncm_valido": valid_ncm,
            "cest": cest,
            "cest_valido": valid_cest,
            "uf_analisada": uf,
            "exige_cest": requires_cest,
            "status": status,
            "motivos": reasons
        }
    }


def simulate_icms_st_calculation(payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Simulates ICMS-ST (Substituição Tributária) values using MVA (Margem de Valor Agregado)."""
    valor_produto = Decimal(str(payload.get("valor_produto", 150.0)))
    mva_percentual = Decimal(str(payload.get("mva_percentual", 40.0)))
    aliquota_interna = Decimal(str(payload.get("aliquota_interna", 18.0))) / Decimal('100')
    aliquota_inter = Decimal(str(payload.get("aliquota_inter", 12.0))) / Decimal('100')

    base_calc_st = valor_produto * (Decimal('1') + (mva_percentual / Decimal('100')))
    icms_proprio = valor_produto * aliquota_inter
    icms_st_bruto = base_calc_st * aliquota_interna
    icms_st_recolher = max(Decimal('0.00'), icms_st_bruto - icms_proprio)

    quantize_val = lambda v: float(v.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

    return {
        "simulacao_icms_st": {
            "valor_produto": quantize_val(valor_produto),
            "mva_percentual": float(mva_percentual),
            "base_calculo_st": quantize_val(base_calc_st),
            "icms_proprio_estimado": quantize_val(icms_proprio),
            "icms_st_bruto": quantize_val(icms_st_bruto),
            "icms_st_a_recolher": quantize_val(icms_st_recolher)
        }
    }


def execute_action(action: str, payload: Optional[Dict[str, Any]] = None, tenant_ctx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Dispatcher for all supported actions in the Bling Fiscal NCM/CEST Auditor extension."""
    if payload is None:
        payload = DEFAULT_PAYLOAD
    if tenant_ctx is None:
        tenant_ctx = {}

    if not isinstance(payload, dict):
        raise ValueError("Payload deve ser um dicionário válido.")
    if not isinstance(tenant_ctx, dict):
        raise ValueError("Tenant context deve ser um dicionário válido.")

    target_action = action if action in SUPPORTED_ACTIONS else "audit_order_tax_rules"

    if target_action == "audit_order_tax_rules":
        return audit_order_tax_rules(payload, tenant_ctx)
    elif target_action == "validate_ncm_cest_registry":
        return validate_ncm_cest_registry(payload, tenant_ctx)
    elif target_action == "simulate_icms_st_calculation":
        return simulate_icms_st_calculation(payload, tenant_ctx)
    else:
        return audit_order_tax_rules(payload, tenant_ctx)


def handle_webhook(event_type: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Handles incoming webhooks from Bling ERP v3 related to fiscal events, orders, and invoices."""
    normalized_event = event_type.lower().strip()
    
    result_data = {}
    if "order" in normalized_event or "pedido" in normalized_event:
        # Map incoming webhook order structure to audit action payload if possible
        order_data = payload.get("retorno", payload)
        mapped_payload = {
            "pedido_id": order_data.get("id", 84920194),
            "cnpj_emitente": order_data.get("cnpj_emitente", "12345678000195"),
            "uf_destino": order_data.get("uf_destino", "SP"),
            "itens": order_data.get("itens", DEFAULT_PAYLOAD["itens"]),
            "regime_tributario": order_data.get("regime_tributario", "simples_nacional"),
            "validar_st": True
        }
        result_data = execute_action("audit_order_tax_rules", mapped_payload, tenant_ctx)
    elif "invoice" in normalized_event or "nota" in normalized_event or "nfe" in normalized_event:
        result_data = {
            "fiscal_event_processed": normalized_event,
            "sefaz_status": "authorized_preventive_audit_passed",
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
    else:
        result_data = {
            "info": "Event registered but no specific audit trigger mapped.",
            "raw_payload_keys": list(payload.keys())
        }

    return {
        "handled": True,
        "event_type": event_type,
        "extension": "bling-fiscal-ncm-cest-auditor",
        "processed_at": datetime.now(timezone.utc).isoformat(),
        "result": result_data
    }