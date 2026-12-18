"""Entrada das rotas /api/relator/* no AWS Lambda: função própria, com o pdfplumber e sem o índice.

Local: uvicorn api.lambda_relator:app --port 8001
"""

from __future__ import annotations

from mangum import Mangum

from api.main import create_app

app = create_app(relator=True)
handler = Mangum(app, lifespan="off")
