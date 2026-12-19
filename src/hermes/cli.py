import typer

from hermes.config import load_settings

app = typer.Typer(add_completion=False)


@app.command()
def main(ctx: typer.Context) -> None:
    """Hermes: local stock and crypto research. Research commands are not available yet."""
    load_settings()
    typer.echo(ctx.get_help())
