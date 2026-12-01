from __future__ import annotations

import os
from pathlib import Path

import typer

from .api import EncStoreClient

app = typer.Typer(help="EncStore client (encryption happens locally)")


def _client(user: str, password: str) -> EncStoreClient:
    client = EncStoreClient(os.getenv("ENCSTORE_URL", "http://localhost:8000"))
    client.login(user, password)
    return client


@app.command()
def register(user: str, password: str):
    EncStoreClient(os.getenv("ENCSTORE_URL", "http://localhost:8000")).register(user, password)
    typer.echo(f"registered {user}")


@app.command()
def upload(user: str, password: str, path: str, mode: str = "replication"):
    typer.echo(_client(user, password).upload_file(path, mode=mode))


@app.command()
def download(user: str, password: str, file_id: str, out: str = "."):
    name, data = _client(user, password).download(file_id)
    Path(out, name).write_bytes(data)
    typer.echo(f"wrote {name}")


@app.command()
def search(user: str, password: str, keyword: str):
    for name in _client(user, password).search(keyword):
        typer.echo(name)


if __name__ == "__main__":
    app()
