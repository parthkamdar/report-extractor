import click
from pathlib import Path
from retrieval.index import build_index
from retrieval.search import search, expand_query
from retrieval.windows import best_window

@click.group()
def main():
    """Retrieval CLI for Report Extractor."""
    pass

@main.command()
@click.argument("db_path", type=click.Path(exists=True, path_type=Path))
@click.option("--rebuild", is_flag=True, help="Rebuild the virtual tables from scratch.")
def index(db_path: Path, rebuild: bool):
    """Build or update FTS5 and Vector indices for ingested snippets."""
    try:
        stats = build_index(db_path, rebuild=rebuild)
        click.echo(f"snippets_total: {stats.snippets_total}")
        click.echo(f"fts_rows: {stats.fts_rows}")
        click.echo(f"vec_rows: {stats.vec_rows}")
        click.echo(f"newly_embedded: {stats.newly_embedded}")
        click.echo(f"embedding_dim: {stats.embedding_dim}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        raise click.Abort()

@main.command(name="search")
@click.argument("db_path", type=click.Path(exists=True, path_type=Path))
@click.argument("query")
@click.option("--doc", default=None, type=str, help="Restrict search to this document filename.")
@click.option("-k", default=10, type=int, help="Number of results to return.")
def search_cmd(db_path: Path, query: str, doc: str | None, k: int):
    """Perform a fused keyword/vector search for a query."""
    try:
        hits = search(db_path, query, k=k, document=doc)
        terms = expand_query(query)
        if not hits:
            click.echo("No matches found.")
            return

        for i, hit in enumerate(hits, 1):
            table_marker = " [TABLE]" if hit.has_table else ""
            click.echo(f"{i}. {hit.filename} (page {hit.page_number}) [score={hit.score:.4f}]{table_marker}")
            win = best_window(hit.text, terms)
            # Indent window text for clean display
            indented_win = "\n".join(f"   {line}" for line in win.splitlines())
            click.echo(indented_win)
            click.echo()
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        raise click.Abort()

if __name__ == "__main__":
    main()
