"""Which download sources a deployment can actually reach right now.

The page, the JSON API and the automatic router all have to answer this the same
way. R103 tightened two of the answers, and the reason they were wrong is worth
keeping:

* `TELEGRAM_USER` used to be measured by 「the bot is healthy」, which said
  nothing about whether the operator had logged an account in.
* `EXHENTAI` used to be measured by 「the service object exists」. The service is
  constructed on every start, so the «Eh 归档» button was lit on a deployment
  that had never configured a paid account, and pressing it only moved the
  failure into the worker.

The bot itself is not a download source any more (R103): it receives messages.
"""

from __future__ import annotations

import asyncio

from app.db.database import Database


def eh_account_available(database: Database) -> bool:
    """Whether at least one EH account is enabled and its credentials verified.

    The condition is the same one the archive/torrent account pool uses
    (`app/exhentai/accounts.py`), because 「can this deployment spend GP」 has to
    mean the same thing everywhere. `verified_credential_revision` is what rules
    out an account whose password was changed but never checked again.
    """
    with database.connection() as connection:
        return connection.execute(
            "SELECT 1 FROM external_accounts "
            "WHERE kind = 'EH' AND enabled = 1 AND deleted_at IS NULL "
            "AND stop_operation_id IS NULL "
            "AND verified_credential_revision = credential_revision "
            "LIMIT 1"
        ).fetchone() is not None


async def eh_account_available_async(database: Database) -> bool:
    """The same probe off the event loop, for a request handler."""
    return await asyncio.to_thread(eh_account_available, database)


__all__ = ["eh_account_available", "eh_account_available_async"]