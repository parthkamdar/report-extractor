import click
import sqlite3
from ingest.pipeline import ingest_folder
from ingest.store import get_connection, list_documents

@click.group()
def cli():
    """Report Extractor — evidence store CLI."""
    pass

@cli.command()
@click.argument("folder", type=click.Path(exists=True, file_okay=False))
@click.option("--db", default="extractor.db", show_default=True,
              help="Path to the SQLite database file.")
def ingest(folder: str, db: str) -> None:
    """Ingest all PDFs in FOLDER into the evidence store."""
    result = ingest_folder(folder, db)

    # Fetch document records to display pages and metadata
    conn = get_connection(db)
    try:
        docs = {d.filename: d for d in list_documents(conn)}
    except sqlite3.OperationalError:
        docs = {}
    finally:
        conn.close()

    error_dict = dict(result.errors)
    skipped_set = set(result.skipped)
    ingested_set = set(result.ingested)

    # Print files in alphabetical order (matching order of processing)
    all_files = sorted(list(ingested_set | skipped_set | set(error_dict.keys())))

    for filename in all_files:
        if filename in ingested_set:
            doc = docs.get(filename)
            if doc:
                company = doc.company if doc.company is not None else "None"
                quarter = doc.quarter if doc.quarter is not None else "None"
                doc_type = doc.doc_type if doc.doc_type is not None else "None"
                click.echo(f"[INGEST] {filename}  ({company} / {quarter} / {doc_type})  {doc.page_count} pages")
            else:
                click.echo(f"[INGEST] {filename}")
        elif filename in skipped_set:
            click.echo(f"[SKIP]   {filename}  already ingested")
        elif filename in error_dict:
            click.echo(f"[ERROR]  {filename}  — {error_dict[filename]}")

    click.echo("---")
    click.echo(f"Ingested: {len(result.ingested)}  Skipped: {len(result.skipped)}  Errors: {len(result.errors)}")

@cli.command(name="list-docs")
@click.option("--db", default="extractor.db", show_default=True,
              help="Path to the SQLite database file.")
def list_docs(db: str) -> None:
    """List all registered documents in the evidence store."""
    try:
        conn = get_connection(db)
        try:
            docs = list_documents(conn)
        finally:
            conn.close()
    except sqlite3.OperationalError:
        click.echo("No documents ingested yet.")
        return

    if not docs:
        click.echo("No documents ingested yet.")
    else:
        click.echo(f"{'ID':<4}{'FILENAME':<17}{'COMPANY':<11}{'QUARTER':<10}{'DOC_TYPE':<20}{'PAGES'}")
        for doc in docs:
            company = doc.company if doc.company is not None else ""
            quarter = doc.quarter if doc.quarter is not None else ""
            doc_type = doc.doc_type if doc.doc_type is not None else ""
            click.echo(f"{doc.id:<4}{doc.filename:<17}{company:<11}{quarter:<10}{doc_type:<20}{doc.page_count}")

if __name__ == "__main__":
    cli()
