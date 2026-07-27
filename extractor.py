"""
Bot de Facturas Argentina - Extractor con Claude AI
Desplegá este archivo en Railway.app (gratis) o corré localmente con ngrok.

Instalación:
    pip install flask anthropic requests

Uso en Make.com:
    HTTP Module → POST → https://tu-app.railway.app/extraer
    Body: { "image_url": "{{url de la imagen de Telegram}}", "tipo": "compra" }
"""

import base64
import json
import re
import anthropic
import requests
from flask import Flask, request, jsonify
import os

app = Flask(__name__)
client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))

PROMPT_EXTRACCION = """Sos un asistente contable especializado en facturas argentinas.
Analizá la imagen de esta factura y extraé los siguientes datos en formato JSON:

{
  "tipo_comprobante": "Factura A / Factura B / Factura C / Ticket / NC A / NC B",
  "numero": "0001-00012345",
  "fecha": "DD/MM/AAAA",
  "proveedor_cliente": "Razón social",
  "cuit": "XX-XXXXXXXX-X",
  "neto_gravado": 0.00,
  "neto_no_gravado": 0.00,
  "iva_21": 0.00,
  "iva_10_5": 0.00,
  "iva_27": 0.00,
  "otros_impuestos": 0.00,
  "total": 0.00,
  "concepto": "descripción breve del bien/servicio"
}

Reglas:
- Si no encontrás un campo, usá null
- Los montos siempre como número decimal, sin símbolo $
- El tipo_comprobante determina si genera crédito fiscal (Factura A) o no (Factura B/C)
- Solo respondé con el JSON, sin texto adicional"""


def descargar_imagen(url: str) -> str:
    """Descarga imagen de Telegram y la convierte a base64."""
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    return base64.standard_b64encode(resp.content).decode("utf-8")


def detectar_mime(url: str) -> str:
    if url.lower().endswith(".pdf"):
        return "application/pdf"
    if url.lower().endswith(".png"):
        return "image/png"
    return "image/jpeg"


def extraer_datos_factura(image_url: str) -> dict:
    """Llama a Claude con la imagen y devuelve los datos estructurados."""
    mime = detectar_mime(image_url)
    imagen_b64 = descargar_imagen(image_url)

    if mime == "application/pdf":
        content_block = {
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": imagen_b64},
        }
    else:
        content_block = {
            "type": "image",
            "source": {"type": "base64", "media_type": mime, "data": imagen_b64},
        }

    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1000,
        messages=[
            {
                "role": "user",
                "content": [
                    content_block,
                    {"type": "text", "text": PROMPT_EXTRACCION},
                ],
            }
        ],
    )

    raw = message.content[0].text.strip()
    raw = re.sub(r"^```json\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    datos = json.loads(raw)
    return datos


def calcular_iva(datos: dict, tipo_operacion: str) -> dict:
    """
    Agrega campos calculados según tipo de operación.
    tipo_operacion: 'compra' (genera crédito fiscal) o 'venta' (genera débito fiscal)
    """
    iva_total = (
        float(datos.get("iva_21") or 0)
        + float(datos.get("iva_10_5") or 0)
        + float(datos.get("iva_27") or 0)
    )

    es_factura_a = datos.get("tipo_comprobante", "").upper().startswith("FACTURA A")

    if tipo_operacion == "compra":
        credito_fiscal = iva_total if es_factura_a else 0
        debito_fiscal = 0
    else:
        debito_fiscal = iva_total
        credito_fiscal = 0

    datos["iva_total"] = round(iva_total, 2)
    datos["credito_fiscal"] = round(credito_fiscal, 2)
    datos["debito_fiscal"] = round(debito_fiscal, 2)
    datos["tipo_operacion"] = tipo_operacion
    return datos


@app.route("/extraer", methods=["POST"])
def extraer():
    """
    Endpoint principal que Make.com llama.
    Body JSON esperado:
        {
            "image_url": "https://api.telegram.org/file/bot.../foto.jpg",
            "tipo": "compra" | "venta"
        }
    """
    body = request.get_json(force=True)
    image_url = body.get("image_url")
    tipo = body.get("tipo", "compra").lower()

    if not image_url:
        return jsonify({"error": "Falta image_url"}), 400
    if tipo not in ("compra", "venta"):
        return jsonify({"error": "tipo debe ser 'compra' o 'venta'"}), 400

    try:
        datos = extraer_datos_factura(image_url)
        datos = calcular_iva(datos, tipo)
        return jsonify({"ok": True, "datos": datos})
    except json.JSONDecodeError as e:
        return jsonify({"error": f"Claude no devolvió JSON válido: {e}"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
