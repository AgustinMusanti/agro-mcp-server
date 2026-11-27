"""Diccionario de datos: descripciones de tablas, vistas y columnas.

Se carga en la tabla `meta_diccionario` durante la ingesta y la usa la tool
`describe_table` para que el modelo entienda unidades y semántica sin adivinar.
La clave '' describe al objeto completo.
"""

from __future__ import annotations

DICTIONARY: dict[str, dict[str, str]] = {
    "dim_fecha": {
        "": "Calendario continuo (todos los días entre la primera y la última fecha con datos).",
        "fecha_id": "Clave numérica yyyymmdd.",
        "fecha": "Fecha ISO yyyy-mm-dd.",
        "dia_semana": "1 = lunes ... 7 = domingo.",
        "es_fin_de_semana": "1 si es sábado o domingo (no hay precios esos días).",
    },
    "dim_producto": {
        "": "Productos agropecuarios: granos y derivados de soja.",
        "codigo": "Código corto: soja, maiz, trigo, girasol, cebada, sorgo, soja_derivados.",
        "tipo": "oleaginosa, cereal o derivado.",
    },
    "dim_fuente": {"": "Fuentes de datos con su organismo y URL."},
    "dim_mercado": {
        "": "Mercados/referencias de precio: fob_oficial (puerto argentino) y cbot (Chicago).",
        "codigo": "fob_oficial o cbot.",
        "unidad": "Unidad del precio (USD/tn).",
    },
    "fact_precio_diario": {
        "": "Precio diario por producto y mercado en USD/tn. Cubre ~5 años (nov-2021 a la fecha). Sin datos en fines de semana ni feriados.",
        "precio_usd_tn": "Precio en dólares por tonelada.",
        "mes_embarque": "Mes de embarque (yyyy-mm) de la posición FOB. NULL en CBOT.",
        "contrato": "Contrato de Chicago vigente (yyyy-mm). Solo en puntos recientes de CBOT; es un futuro continuo, así que hay saltos en los cambios de contrato.",
    },
    "fact_basis_puerto": {
        "": "Basis puerto = FOB oficial - Chicago de la misma fecha, en USD/tn. Solo soja, maíz y trigo (girasol, cebada y sorgo no cotizan en Chicago).",
        "basis_usd_tn": "FOB oficial menos CBOT, USD/tn. Positivo = el puerto argentino paga por encima de Chicago.",
    },
    "fact_tipo_cambio": {
        "": "Dólar mayorista de referencia del BCRA (Comunicación A 3500), días hábiles.",
        "a3500_ars_usd": "Pesos por dólar.",
    },
    "fact_produccion": {
        "": "Producción por campaña de soja, maíz y trigo (MAGyP, datos abiertos). 15 campañas por producto.",
        "campania_inicio": "Año de inicio: 2024 = campaña 2024/25.",
        "campania": "Etiqueta de campaña, por ejemplo 2024/25.",
        "produccion_tn": "Toneladas producidas.",
        "es_provisoria": "1 en las dos últimas campañas de cada producto (cifras provisorias).",
    },
    "ref_retenciones": {
        "": "Derechos de exportación vigentes y previstos según el Decreto 423/2026 (cargado a mano desde la norma).",
        "alicuota_actual_pct": "Alícuota vigente en %, según el snapshot de alicuotas_al_mes.",
        "alicuotas_al_mes": "Mes (yyyy-mm) al que corresponden las alícuotas 'actuales': fecha de corte del snapshot. NO es la fecha de entrada en vigencia (el decreto es de junio de 2026 y las alícuotas pueden haber cambiado antes).",
        "alicuota_dic2027_pct": "Alícuota prevista a diciembre de 2027, en %.",
        "alicuota_dic2028_pct": "Alícuota prevista a diciembre de 2028, en %.",
        "dic2027_aproximada": "1 si el valor 2027 es una estimación del cronograma gradual.",
        "dic2028_aproximada": "1 si el valor 2028 es una estimación del cronograma gradual.",
    },
    "ref_gastos_embarque": {
        "": "Gastos de embarque supuestos por producto, en USD/tn. Se restan al FOB (junto con retenciones) para estimar el FAS teórico.",
        "usd_tn": "USD por tonelada.",
        "referencia": "BCR = validado contra la planilla de la Bolsa de Comercio de Rosario; default = valor por defecto de USD 15.",
    },
    "meta_diccionario": {"": "Este diccionario de datos."},
    "meta_ingesta": {"": "Metadata de la última ingesta: fecha, origen y conteos de filas."},
    "v_precio_diario": {
        "": "Precios diarios con dimensiones resueltas. Filtrar por producto y mercado ('fob_oficial' o 'cbot').",
    },
    "v_fob_vs_cbot": {
        "": "FOB oficial, Chicago, basis publicado y dólar A3500 lado a lado, un registro por fecha y producto con FOB. cbot/basis son NULL en girasol, cebada y sorgo.",
    },
    "v_fob_en_pesos": {"": "FOB oficial en ARS/tn (FOB x A3500 del mismo día). Solo fechas con A3500."},
    "v_precio_mensual": {"": "Promedio, mínimo y máximo mensual por producto y mercado."},
    "v_produccion": {
        "": "Producción por campaña con el producto resuelto.",
        "produccion_mt": "Millones de toneladas.",
    },
    "v_retenciones": {"": "Retenciones con el producto resuelto."},
}
