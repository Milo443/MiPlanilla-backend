def get_planilla_html_template(content: str) -> str:
    return f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8" />
    <title>Miplanilla.com | Pago Presencial</title>
    <style>
        @page {{
            size: letter portrait;
            margin: 0.2cm;
        }}
        body {{ 
            font-family: Arial, Helvetica, sans-serif; 
            font-size: 15px;
            color: #333;
            margin: 0;
            padding: 0;
            line-height: 1.1;
        }}
        #print {{ display: block !important; width: 100%; }}
        #cabezotePinUnico {{ text-align: center; margin-bottom: 2px; border-bottom: 1px solid #f60; padding-bottom: 2px; }}
        #cabezotePinUnico img {{ width: 150px; }}
        
        #informacionEncabezado ul {{ list-style: none; padding: 0; margin: 0; width: 100%; }}
        .columnaIzquierda {{ float: left; width: 50%; }}
        .columnaDerecha {{ float: right; width: 50%; text-align: right; }}
        .clear {{ clear: both; height: 0; overflow: hidden; }}
        
        #datosInfo ul {{ list-style: none; padding: 0; margin: 2px 0; }}
        .nombreDato {{ font-weight: bold; width: 100px; display: inline-block; border-bottom: 1px #ccc dotted; }}
        .valorDato {{ display: inline-block; width: 180px; border-bottom: 1px #ccc dotted; }}
        
        #fechaValorInfo {{ background-color: #f8f9fa; border: 1px solid #dee2e6; padding: 3px; margin: 3px 0; overflow: hidden; }}
        .titularFecha {{ float: left; width: 48%; padding: 0 3px; border-right: 1px solid #ccc; }}
        .titularFecha h3 {{ font-size: 9px; margin: 0; color: #f60; }}
        .titularFecha h4 {{ font-size: 11px; margin: 2px 0; color: #333; }}
        .formatoNota {{ font-size: 7px; color: #666; font-style: italic; display: block; }}
        
        #listadoAdmins {{ margin-top: 3px; }}
        #listadoAdmins .titulo {{ font-weight: bold; font-size: 9px; color: #333; border-bottom: 1px solid #333; display: block; }}
        #listadoAdmins ul {{ list-style: none; padding: 0; margin: 0; }}
        #listadoAdmins li {{ border-bottom: 1px #eee solid; padding: 1px 0; }}
        
        #pinUnico, #pinNormal {{ border: 1px solid #84d1e1; border-radius: 4px; padding: 5px; margin-top: 3px; background-color: #f0faff; }}
        #pinUnico h3, #pinNormal h3 {{ font-size: 9px; color: #f60; margin: 0 0 3px 0; }}
        
        #numeroPinUnico, #numeroPinNormal {{ background-color: #fff; border: 1px dashed #f60; padding: 3px; text-align: center; margin: 2px 0; }}
        #numeroPinUnico h4, #numeroPinNormal h4 {{ font-size: 16px; margin: 2px 0; color: #6D3330; }}
        
        .nota01, .nota03 {{ font-size: 8px; font-weight: bold; display: block; margin: 2px 0; }}
        ul.nota02 {{ margin: 2px 0; padding-left: 10px; font-size: 8px; }}
        
        p {{ margin: 2px 0; }}
        br {{ line-height: 2px; }}
        
        @media print {{
            .alert-print {{ display: none !important; }}
        }}
    </style>
</head>
<body>
    <div class="alert-print"><strong>Comprobante de Pago:</strong> Este documento es el resumen oficial de su planilla generada en Miplanilla.com.</div>
    <div id="print">
        {content}
    </div>
</body>
</html>
"""
