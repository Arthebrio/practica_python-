"""
================================================================================
📜 LEXIA - EXTRACTOR DE FICHAS INDIVIDUALES SCJN (MÓDULO 1 INDIVIDUALES)
================================================================================
Procesa fichas individuales descargadas de sjf2.scjn.gob.mx en 'data/',
separando las 3 columnas de cabecera por coordenadas para evitar mezclas,
extrayendo Mes/Año desde 'Fuente:' y generando 'output/tesis_definitivas_master.json'.
Tolera PDFs corruptos o vacíos sin detener el lote.
"""

import re
import json
import yaml
import logging
import pdfplumber
from pathlib import Path

# ------------------------------------------------------------------------------
# ⚙️ CONFIGURACIÓN Y LOGS DUALES
# ------------------------------------------------------------------------------
CONFIG_PATH = Path("config.yaml")
if not CONFIG_PATH.exists():
    raise FileNotFoundError("❌ No se encontró 'config.yaml' en la raíz del proyecto.")

with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    CONFIG = yaml.safe_load(f)

Path("output").mkdir(exist_ok=True)

logger = logging.getLogger("LEXIA_Individuales")
logger.setLevel(logging.DEBUG)

log_formatter = logging.Formatter("%(asctime)s - [%(levelname)s] - %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

file_handler = logging.FileHandler("output/extractor_auditoria.log", encoding="utf-8")
file_handler.setLevel(logging.DEBUG)
file_handler.setFormatter(log_formatter)

console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)
console_handler.setFormatter(log_formatter)

if not logger.handlers:
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)


# ------------------------------------------------------------------------------
# 🧹 LIMPIEZA DE IMPRENTA Y ENCABEZADOS REPETIDOS
# ------------------------------------------------------------------------------
def limpiar_imprenta(texto: str) -> str:
    texto = re.sub(r'Pág\.\s+\d+\s+de\s+\d+.*?\n?', '', texto, flags=re.IGNORECASE)
    texto = re.sub(r'Fecha\s+de\s+impresión\s+\d{2}/\d{2}/\d{4}.*?\n?', '', texto, flags=re.IGNORECASE)
    texto = re.sub(r'https?://sjf2\.scjn\.gob\.mx/detalle/tesis/\d+\s*\n?', '', texto, flags=re.IGNORECASE)
    texto = re.sub(r'Suprema\s+Corte\s*\n\s*de\s+Justicia\s+de\s+la\s+Nación\s*\n?', '', texto, flags=re.IGNORECASE)
    texto = re.sub(r'^\s*Semanario\s+Judicial\s+de\s+la\s+Federación\s*\n?', '', texto, flags=re.IGNORECASE | re.MULTILINE)
    texto = re.sub(r'^\s*Tesis\s*\n', '', texto, flags=re.MULTILINE)
    return re.sub(r'\n{3,}', '\n\n', texto).strip()


# ------------------------------------------------------------------------------
# 📅 FECHA PRAGMÁTICA DESDE 'FUENTE:' (MES Y AÑO DE GACETA)
# ------------------------------------------------------------------------------
def extraer_fecha_desde_fuente(texto_fuente: str) -> dict:
    meses_cfg = CONFIG.get("meses", {})
    meses_regex = "|".join(meses_cfg.keys()) if meses_cfg else (
        "enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre"
    )

    # 1. Mes y Año explícitos en Fuente (ej. "Mayo de 2013", "Diciembre de 2012")
    match_mes_anio = re.search(rf'\b({meses_regex})\s+de\s+(\d{{4}})\b', texto_fuente, re.IGNORECASE)
    if match_mes_anio:
        mes_nombre, anio = match_mes_anio.groups()
        mes_num = meses_cfg.get(mes_nombre.lower(), "01")
        return {
            "fecha_publicacion": f"{anio}-{mes_num}-01",
            "fecha_publicacion_texto": f"{mes_nombre.capitalize()} de {anio} (Gaceta)"
        }

    # 2. Respaldo si una ficha muy antigua solo trae Año en Fuente
    match_anio = re.search(r'\b(19\d{2}|20\d{2})\b', texto_fuente)
    if match_anio:
        anio = match_anio.group(1)
        return {
            "fecha_publicacion": f"{anio}-01-01",
            "fecha_publicacion_texto": f"Año {anio} (Gaceta)"
        }

    return {"fecha_publicacion": "1900-01-01", "fecha_publicacion_texto": "N/A"}


# ------------------------------------------------------------------------------
# 🧠 PARSER DE FICHA INDIVIDUAL POR COORDENADAS
# ------------------------------------------------------------------------------
def parsear_ficha_individual(ruta_pdf: Path) -> dict:
    try:
        with pdfplumber.open(ruta_pdf) as pdf:
            if not pdf.pages:
                logger.error(f"❌ [{ruta_pdf.name}] PDF sin páginas (archivo vacío).")
                return {}

            p1 = pdf.pages[0]
            ancho = p1.width
            alto = p1.height
            palabras = p1.extract_words()

            # Localizar el límite inferior de la cabecera ("página XXXX" en Fuente)
            y_inicio_cabecera = 0
            y_fin_cabecera = alto * 0.35

            for w in palabras:
                if w["text"] == "Registro":
                    y_inicio_cabecera = max(0, w["top"] - 5)
                elif w["text"].lower().startswith("página"):
                    y_fin_cabecera = w["bottom"] + 6
                    break

            # Recortar las 3 columnas de la cabecera en página 1
            caja_izq = (0, y_inicio_cabecera, ancho * 0.33, y_fin_cabecera)
            caja_cen = (ancho * 0.33, y_inicio_cabecera, ancho * 0.67, y_fin_cabecera)
            caja_der = (ancho * 0.67, y_inicio_cabecera, ancho, y_fin_cabecera)

            txt_izq = p1.crop(caja_izq).extract_text() or ""
            txt_cen = p1.crop(caja_cen).extract_text() or ""
            txt_der = p1.crop(caja_der).extract_text() or ""

            # Extraer campos limpios de cada columna
            reg_match = re.search(r'Registro digital:\s*(\d+)', txt_izq)
            if not reg_match:
                reg_match = re.search(r'Registro digital:\s*(\d+)', p1.extract_text() or "")
            registro = int(reg_match.group(1)) if reg_match else None

            if not registro:
                logger.warning(f"⚠️ [{ruta_pdf.name}] Omitido: no se encontró Registro digital.")
                return {}

            inst_match = re.search(r'Instancia:\s*(.+?)(?=\s*Tesis:|$)', txt_izq, re.DOTALL)
            instancia = re.sub(r'\s+', ' ', inst_match.group(1)).strip() if inst_match else "N/A"

            clave_match = re.search(r'Tesis:\s*(.+)$', txt_izq, re.DOTALL)
            clave_tesis = re.sub(r'\s+', ' ', clave_match.group(1)).strip() if clave_match else "N/A"

            epocas_pattern = "|".join(CONFIG.get("epocas_validas", ["Duodécima", "Undécima", "Décima", "Novena", "Octava", "Séptima", "Sexta", "Quinta"]))
            epoca_match = re.search(rf'((?:{epocas_pattern})\s+Época)', txt_cen, re.IGNORECASE)
            epoca = epoca_match.group(1).title() if epoca_match else "N/A"

            fuente_match = re.search(r'Fuente:\s*(.+)$', txt_cen, re.DOTALL)
            fuente_limpia = re.sub(r'\s+', ' ', fuente_match.group(1)).strip() if fuente_match else ""
            fechas = extraer_fecha_desde_fuente(fuente_limpia)

            mat_match = re.search(r'Materia\(s\):\s*(.+?)(?=\s*Tipo:|$)', txt_der, re.DOTALL)
            materia = re.sub(r'\s+', ' ', mat_match.group(1)).strip() if mat_match else "N/A"

            tipo_match = re.search(r'Tipo:\s*(Jurisprudencia|Aislada)', txt_der, re.IGNORECASE)
            tipo = tipo_match.group(1).capitalize() if tipo_match else "N/A"

            # Cuerpo completo: resto de página 1 debajo de cabecera + páginas siguientes
            cuerpo_p1 = p1.crop((0, y_fin_cabecera, ancho, alto)).extract_text() or ""
            paginas_resto = [cuerpo_p1]
            for p in pdf.pages[1:]:
                t = p.extract_text()
                if t:
                    paginas_resto.append(t)

            cuerpo_limpio = limpiar_imprenta("\n".join(paginas_resto))

    except Exception as e:
        logger.error(f"❌ [{ruta_pdf.name}] PDF corrupto o ilegible ({e}). Se omite y continúa el lote.")
        return {}

    # Separar Rubro y Texto dentro del cuerpo limpio
    rubro = "N/A"
    texto = "N/A"

    match_texto = re.search(r'\n\s*([A-ZÁÉÍÓÚÑ][a-zñáéíóú0-9"“][^\n]+)', cuerpo_limpio)
    if match_texto:
        idx_texto = match_texto.start()
        rubro = re.sub(r'\s+', ' ', cuerpo_limpio[:idx_texto]).strip()
        texto_desde_inicio = cuerpo_limpio[idx_texto:].strip()

        fin_match = re.search(
            r'\n(?=(?:PRIMERA SALA|SEGUNDA SALA|PLENO|PLENO EN MATERIA|[A-ZÁÉÍÓÚÑ\s]+TRIBUNAL COLEGIADO|TRIBUNALES COLEGIADOS|Amparo\s+(?:en\s+revisión|directo)|Contradicción\s+de\s+tesis|Incidente\s+de|Acción\s+de\s+inconstitucionalidad|Controversia\s+constitucional|Recurso\s+de|Queja|Solicitud\s+de|Tesis\s+de\s+jurisprudencia|Nota:))',
            texto_desde_inicio
        )
        texto = texto_desde_inicio[:fin_match.start()].strip() if fin_match else texto_desde_inicio.strip()

    datos = {
        "registro_digital": registro,
        "tipo": tipo,
        "epoca": epoca,
        "materia": materia,
        "clave_tesis": clave_tesis,
        "instancia": instancia,
        "fecha_publicacion": fechas["fecha_publicacion"],
        "fecha_publicacion_texto": fechas["fecha_publicacion_texto"],
        "rubro": rubro,
        "texto": texto,
        "archivo_origen": ruta_pdf.name
    }

    faltantes = [k for k, v in datos.items() if v in ["N/A", None, ""]]
    if faltantes or fechas["fecha_publicacion"] == "1900-01-01":
        logger.warning(f"  ⚠️ Reg. {registro} ({ruta_pdf.name}): Revisar campos {faltantes} | Fecha: {fechas['fecha_publicacion']}")
    else:
        logger.debug(f"  ✅ Reg. {registro}: {fechas['fecha_publicacion_texto']} | {instancia} | {materia}")

    return datos


# ------------------------------------------------------------------------------
# 🚀 PROCESAMIENTO EN LOTE
# ------------------------------------------------------------------------------
def ejecutar_modulo1_individuales():
    carpeta_data = Path("data")
    archivos_pdf = sorted(list(carpeta_data.glob("*.pdf")))

    if not archivos_pdf:
        logger.error("❌ No se encontraron archivos PDF en 'data/'.")
        return

    logger.info("============================================================")
    logger.info(f"📂 BATCH INDIVIDUALES INICIADO: {len(archivos_pdf)} archivos PDF.")
    logger.info("============================================================\n")

    resultados = []
    fallidos = []

    for idx, pdf_fuente in enumerate(archivos_pdf, 1):
        logger.info(f"📄 [{idx}/{len(archivos_pdf)}] Procesando: {pdf_fuente.name}")
        datos = parsear_ficha_individual(pdf_fuente)
        if datos.get("registro_digital"):
            resultados.append(datos)
        else:
            fallidos.append(pdf_fuente.name)

    archivo_salida = Path("output/tesis_definitivas_master.json")
    archivo_salida.write_text(json.dumps(resultados, indent=2, ensure_ascii=False), encoding="utf-8")

    logger.info("\n============================================================")
    logger.info(f"🎉 EXTRACCIÓN INDIVIDUAL CONCLUIDA: {len(resultados)} tesis listas, {len(fallidos)} fallidas.")
    if fallidos:
        logger.warning(f"⚠️ Archivos dañados o sin registro (volver a descargar): {fallidos}")
    logger.info(f"💾 JSON guardado en: {archivo_salida}")
    logger.info("============================================================\n")


if __name__ == "__main__":
    ejecutar_modulo1_individuales()