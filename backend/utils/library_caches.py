'''Stop libraries from keeping a cache in the server user's home directory.

Some of the libraries the executor offers create a per-user cache folder the first time they run:
Biopython's Entrez parser writes DTD files to `~/.config/biopython`, and the ChEMBL client keeps
an SQLite response cache under `~`. Inside a checked call those writes are refused, and the
libraries do not cope: the DTD reader stops on the refusal and the ChEMBL client raises.

The obvious remedy, letting those folders be written, would give every conversation a shared place
to leave files for the others, and to poison what the libraries read back. So the caches are turned
off instead. What they saved was a download that is cheap to repeat.

`configure` runs once, from the executor's warm-up, outside any check.
'''

from __future__ import annotations

from app.config import logger


def configure() -> None:
    '''Switch off the home-directory caches of the libraries known to keep one.'''

    try:
        # Importing the parser creates ~/.config/biopython, as it always has, here and not in a call
        from Bio.Entrez import Parser

        Parser.DataHandler.local_dtd_dir = None
        Parser.DataHandler.local_xsd_dir = None
    except Exception as exc:  # noqa: BLE001 - Biopython is optional
        logger.info('library_caches: Biopython not configured: %s', type(exc).__name__)

    try:
        from chembl_webresource_client.settings import Settings

        Settings.Instance().CACHING = False
    except Exception as exc:  # noqa: BLE001 - the ChEMBL client is optional
        logger.info('library_caches: ChEMBL client not configured: %s', type(exc).__name__)


__all__ = ['configure']
