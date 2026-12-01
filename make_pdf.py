# -*- coding: utf-8 -*-
import os
import sys
import re
import subprocess
import markdown
from pygments.formatters import HtmlFormatter

md_path = r'e:\HUDSON_POS\DEVELOPER_DOCUMENTATION.md'
html_path = r'e:\HUDSON_POS\DEVELOPER_DOCUMENTATION.html'
pdf_path = r'e:\HUDSON_POS\DEVELOPER_DOCUMENTATION.pdf'

with open(md_path, 'r', encoding='utf-8') as f:
    text = f.read()

# 1. Extract Mermaid blocks first so markdown parser never touches them or inserts <p> tags
mermaid_blocks = []
def save_mermaid(match):
    idx = len(mermaid_blocks)
    code = match.group(1).strip()
    mermaid_blocks.append(code)
    return f'<!--MERMAID_PLACEHOLDER_{idx}-->'

text = re.sub(r'```mermaid\n(.*?)```', save_mermaid, text, flags=re.DOTALL)

# 2. Replace markdown alert callouts with styled HTML div
def replace_alerts(match):
    kind = match.group(1).upper()
    content = match.group(2).strip()
    color_map = {
        'NOTE': ('#0969da', '#ddf4ff', 'Note'),
        'TIP': ('#1a7f37', '#dafbe1', 'Tip'),
        'IMPORTANT': ('#8250df', '#fbefff', 'Important'),
        'WARNING': ('#9a6700', '#fff8c5', 'Warning'),
        'CAUTION': ('#cf222e', '#ffebe9', 'Caution'),
    }
    border, bg, title = color_map.get(kind, ('#0969da', '#ddf4ff', kind.capitalize()))
    return f'<div class="alert-box" style="border-left: 4px solid {border}; background-color: {bg}; padding: 12px 16px; margin: 16px 0; border-radius: 4px;"><strong style="color: {border};">{title}:</strong> {content}</div>'

text = re.sub(r'>\s*\[\!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*?)(?=\n\n|\n(?=[^>])|\Z)', replace_alerts, text, flags=re.DOTALL)

# 3. Parse Markdown
pygments_css = HtmlFormatter(style='default').get_style_defs('.codehilite')
html_content = markdown.markdown(text, extensions=['extra', 'codehilite', 'toc', 'tables'])

# 4. Restore pure clean Mermaid blocks
for i, code in enumerate(mermaid_blocks):
    placeholder = f'<!--MERMAID_PLACEHOLDER_{i}-->'
    # Wrap in clean div with class mermaid
    replacement = f'<div class="mermaid">\n{code}\n</div>'
    html_content = html_content.replace(placeholder, replacement)
    html_content = html_content.replace(f'<p>{placeholder}</p>', replacement)

full_html = f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Hudson POS Suite - Developer Documentation</title>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"></script>
<script>
    document.addEventListener("DOMContentLoaded", function() {{
        mermaid.initialize({{
            startOnLoad: true,
            theme: 'neutral',
            securityLevel: 'loose',
            flowchart: {{ htmlLabels: true, curve: 'basis' }}
        }});
    }});
</script>
<style>
@page {{
    size: A4;
    margin: 20mm 15mm 20mm 15mm;
    @bottom-right {{
        content: counter(page);
    }}
}}
body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    font-size: 10pt;
    line-height: 1.6;
    color: #1f2328;
    background: #ffffff;
    margin: 0;
    padding: 0;
}}
.cover-page {{
    text-align: center;
    padding-top: 100px;
    padding-bottom: 80px;
    page-break-after: always;
    break-after: page;
}}
.cover-title {{
    font-size: 28pt;
    font-weight: 800;
    color: #0f172a;
    margin-bottom: 12px;
}}
.cover-subtitle {{
    font-size: 14pt;
    color: #475569;
    margin-bottom: 40px;
}}
.cover-badge {{
    display: inline-block;
    padding: 6px 14px;
    font-size: 9pt;
    font-weight: 600;
    background: #e2e8f0;
    color: #334155;
    border-radius: 20px;
    margin: 4px;
}}
.cover-meta {{
    margin-top: 80px;
    font-size: 9.5pt;
    color: #64748b;
    line-height: 1.9;
}}
h1 {{
    font-size: 18pt;
    color: #0f172a;
    border-bottom: 2px solid #e2e8f0;
    padding-bottom: 6px;
    margin-top: 36px;
    page-break-after: avoid;
    break-after: avoid;
}}
h2 {{
    font-size: 14pt;
    color: #1e293b;
    border-bottom: 1px solid #e2e8f0;
    padding-bottom: 4px;
    margin-top: 28px;
    page-break-after: avoid;
    break-after: avoid;
}}
h3 {{
    font-size: 11.5pt;
    color: #334155;
    margin-top: 20px;
    page-break-after: avoid;
    break-after: avoid;
}}
p, li {{
    color: #334155;
}}
table {{
    width: 100%;
    border-collapse: collapse;
    margin: 16px 0;
    font-size: 9pt;
    page-break-inside: avoid;
    break-inside: avoid;
}}
th, td {{
    border: 1px solid #cbd5e1;
    padding: 7px 10px;
    text-align: left;
    vertical-align: top;
}}
th {{
    background-color: #f1f5f9;
    font-weight: 600;
    color: #0f172a;
}}
tr:nth-child(even) {{
    background-color: #f8fafc;
}}
pre, code {{
    font-family: Consolas, "Liberation Mono", Menlo, Courier, monospace;
    font-size: 8.5pt;
}}
code {{
    background: #f1f5f9;
    padding: 2px 4px;
    border-radius: 4px;
    color: #0f172a;
    border: 1px solid #e2e8f0;
}}
pre {{
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 10px;
    overflow-x: auto;
    page-break-inside: avoid;
    break-inside: avoid;
    white-space: pre-wrap;
    word-break: break-word;
}}
pre code {{
    background: transparent;
    border: none;
    padding: 0;
}}
.alert-box {{
    page-break-inside: avoid;
    break-inside: avoid;
}}
.mermaid {{
    text-align: center;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 14px;
    margin: 16px 0;
    page-break-inside: avoid;
    break-inside: avoid;
    font-size: 8.5pt;
}}
.mermaid svg {{
    max-width: 100% !important;
    height: auto !important;
}}
blockquote {{
    border-left: 4px solid #cbd5e1;
    margin: 14px 0;
    padding: 6px 14px;
    color: #475569;
    background: #f8fafc;
    page-break-inside: avoid;
    break-inside: avoid;
}}
hr {{
    border: none;
    border-top: 1px solid #e2e8f0;
    margin: 28px 0;
}}
a {{
    color: #2563eb;
    text-decoration: none;
}}
{pygments_css}
</style>
</head>
<body>
<div class="cover-page">
    <div class="cover-title">Hudson POS Suite</div>
    <div class="cover-subtitle">Developer Architecture &amp; Technical Reference Manual</div>
    <div>
        <span class="cover-badge">Odoo 20.0 Enterprise &amp; Community Bridge</span>
        <span class="cover-badge">POS Table Booking Bridge</span>
        <span class="cover-badge">QR Virtual Waitlist</span>
        <span class="cover-badge">Progressive Demo Data Engine</span>
    </div>
    <div class="cover-meta">
        <strong>Author:</strong> Hudson Software Solutions<br>
        <strong>Scope:</strong> Backend ORM Models, Concurrency Locking, OWL POS Patches, Dynamic Autoloading<br>
        <strong>Modules:</strong> hudson_pos_booking &bull; hudson_pos_waitlist &bull; hudson_pos_demo_data &bull; hudson_kitchen_display<br>
        <strong>Date:</strong> November 2026
    </div>
</div>

<div class="doc-content">
{html_content}
</div>
</body>
</html>'''

with open(html_path, 'w', encoding='utf-8') as f:
    f.write(full_html)

print('HTML generated at', html_path)

# Execute Edge headless with virtual time budget so mermaid renders completely
edge_bin = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
if not os.path.exists(edge_bin):
    edge_bin = r'C:\Program Files\Google\Chrome\Application\chrome.exe'

cmd = [
    edge_bin,
    '--headless',
    '--disable-gpu',
    '--no-pdf-header-footer',
    '--virtual-time-budget=6000',
    '--run-all-compositor-stages-before-draw',
    f'--print-to-pdf={pdf_path}',
    html_path,
]

print('Running browser print-to-pdf with virtual time budget...')
res = subprocess.run(cmd, capture_output=True, text=True)
if res.returncode == 0 and os.path.exists(pdf_path):
    print('SUCCESS: PDF created at', pdf_path, 'Size:', os.path.getsize(pdf_path), 'bytes')
else:
    print('Browser export failed. Returncode:', res.returncode, 'Stderr:', res.stderr)
