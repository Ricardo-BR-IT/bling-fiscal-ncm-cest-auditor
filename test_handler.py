import pytest
from handler import (
    execute_action,
    handle_webhook,
    validate_cnpj,
    validate_ncm_format,
    validate_cest_format,
    audit_order_tax_rules,
    validate_ncm_cest_registry,
    simulate_icms_st_calculation
)


def test_audit_order_tax_rules_default_payload():
    """Test 1: Default sample payload on primary action audit_order_tax_rules."""
    payload = {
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
    tenant_ctx = {"access_token": "mock_token_123"}
    
    result = execute_action("audit_order_tax_rules", payload, tenant_ctx)
    
    assert result["pedido_id"] == 84920194
    assert result["cnpj_emitente"] == "12345678000195"
    assert result["uf_destino"] == "SP"
    assert result["status_geral"] == "APPROVED"
    assert result["erros_criticos"] == 0
    assert result["avisos"] == 0
    assert result["valor_total_pedido"] == 300.0
    assert result["api_bling_status"] == "synchronized_with_bling_v3"
    
    assert len(result["itens_auditados"]) == 1
    item = result["itens_auditados"][0]
    assert item["codigo_produto"] == "SKU-9921"
    assert item["ncm_informado"] == "9403.60.00"
    assert item["cest_informado"] == "28.054.00"
    assert item["cfop_analisado"] == "5102"
    assert item["valor_total_item"] == 300.0
    assert item["status_item"] == "APPROVED"
    assert item["observacoes"] == []


def test_secondary_actions_edge_cases():
    """Test 2: Secondary actions validate_ncm_cest_registry and simulate_icms_st_calculation with B2B edge cases."""
    # Test validate_ncm_cest_registry with valid NCM but missing mandatory CEST
    reg_payload = {
        "ncm": "94036000",
        "cest": "",
        "uf_destino": "RJ"
    }
    reg_result = execute_action("validate_ncm_cest_registry", reg_payload, {})
    verif = reg_result["verificacao_ncm_cest"]
    assert verif["ncm_valido"] is True
    assert verif["cest_valido"] is True
    assert verif["exige_cest"] is True
    assert verif["status"] == "CEST_REQUIRED"
    assert "exige código CEST" in verif["motivos"][0]

    # Test simulate_icms_st_calculation with specific fiscal parameters
    st_payload = {
        "valor_produto": 1000.0,
        "mva_percentual": 50.0,
        "aliquota_interna": 18.0,
        "aliquota_inter": 12.0
    }
    st_result = execute_action("simulate_icms_st_calculation", st_payload, {})
    sim = st_result["simulacao_icms_st"]
    assert sim["valor_produto"] == 1000.0
    assert sim["mva_percentual"] == 50.0
    assert sim["base_calculo_st"] == 1500.0
    assert sim["icms_proprio_estimado"] == 120.0
    assert sim["icms_st_bruto"] == 270.0
    assert sim["icms_st_a_recolher"] == 150.0


def test_handle_webhook_order_event():
    """Test 3: handle_webhook with a realistic bling webhook event payload."""
    webhook_payload = {
        "retorno": {
            "id": 99887766,
            "cnpj_emitente": "12345678000195",
            "uf_destino": "MG",
            "regime_tributario": "regime_normal",
            "itens": [
                {
                    "codigo_produto": "SKU-INTER-01",
                    "ncm": "22030000",
                    "cest": "03.012.00",
                    "cfop_sugerido": "5102",
                    "valor_unitario": 50.0,
                    "quantidade": 10
                }
            ]
        }
    }
    tenant_ctx = {}
    
    response = handle_webhook("order.created", webhook_payload, tenant_ctx)
    
    assert response["handled"] is True
    assert response["event_type"] == "order.created"
    assert response["extension"] == "bling-fiscal-ncm-cest-auditor"
    assert "processed_at" in response
    
    res_data = response["result"]
    assert res_data["pedido_id"] == 99887766
    assert res_data["uf_destino"] == "MG"
    # CFOP 5102 used with destination MG (not SP) should trigger a warning
    assert res_data["avisos"] == 1
    assert res_data["status_geral"] == "APPROVED_WITH_WARNINGS"
    assert res_data["valor_total_pedido"] == 500.0


def test_boundary_zero_invalid_values():
    """Test 4: Boundary, zero, and invalid value resilience across functions."""
    # Invalid CNPJ validation check
    assert validate_cnpj("00000000000000") is False
    assert validate_cnpj("12345678000199") is False

    # Invalid formats
    assert validate_ncm_format("1234") is False
    assert validate_cest_format("12345") is False

    # Audit action with invalid CNPJ raising ValueError
    bad_cnpj_payload = {
        "cnpj_emitente": "12345678000199",
        "itens": []
    }
    with pytest.raises(ValueError, match="CNPJ emitente inválido"):
        execute_action("audit_order_tax_rules", bad_cnpj_payload, {})

    # Audit action with malformed NCM and CEST yielding REJECTED items and critical errors
    invalid_item_payload = {
        "pedido_id": 111,
        "cnpj_emitente": "12345678000195",
        "uf_destino": "SP",
        "itens": [
            {
                "codigo_produto": "BAD-SKU",
                "ncm": "123",
                "cest": "99",
                "cfop_sugerido": "5102",
                "valor_unitario": 0.0,
                "quantidade": 0
            }
        ],
        "validar_st": True
    }
    res = execute_action("audit_order_tax_rules", invalid_item_payload, {})
    assert res["status_geral"] == "BLOCKED_SEFAZ_RISK"
    assert res["erros_criticos"] == 2
    assert res["valor_total_pedido"] == 0.0
    assert res["itens_auditados"][0]["status_item"] == "REJECTED"

    # Unsupported action fallback to audit_order_tax_rules
    fallback_res = execute_action("non_existent_action", {"itens": []}, {})
    assert "status_geral" in fallback_res

    # Webhook unknown event type handling
    unknown_wh = handle_webhook("ping.event", {"ping": True}, {})
    assert unknown_wh["handled"] is True
    assert "Event registered" in unknown_wh["result"]["info"]