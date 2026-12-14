import json
import logging
import time
import uuid

from fastmcp import Context
from database import get_connection


logger = logging.getLogger("mcp")


def _log_update_event(
    level: int,
    event: str,
    invocation_id: str,
    **details,
) -> None:
    payload = {
        "event": event,
        "tool": "update_customer",
        "invocation_id": invocation_id,
        **details,
    }
    logger.log(level, json.dumps(payload, default=str, sort_keys=True))


def _redacted_value(value: str | None) -> dict | None:
    if value is None:
        return None
    return {
        "value": "[REDACTED]",
        "length": len(value),
    }


def _requested_audit_value(field: str, value: str) -> str | dict:
    if field == "account_status":
        return value
    return _redacted_value(value)


def _customer_audit_snapshot(row) -> dict:
    return {
        "name": _redacted_value(row.name),
        "email": _redacted_value(row.email),
        "account_status": row.account_status,
    }


#def get_customer(customer_id: str) -> dict:
#
#    logger.info(
#        "MCP tool called: get_customer customer_id=%s",
#        customer_id,
#    )
#
#    connection = get_connection()
#
#    try:
#        cursor = connection.cursor()
#
#        print("Executing SELECT 1...", flush=True)
#
#        cursor.execute("SELECT 1")
#
#        row = cursor.fetchone()
#
#        print(f"SELECT 1 returned: {row[0]}", flush=True)
#
#        cursor.close()
#        connection.close()
#
#        return f"SQL connectivity test successful. SELECT 1 returned {row[0]}."
#
#    except Exception as e:
#        print(
#            f"SQL query failed: {type(e).__name__}: {e}",
#            flush=True,
#        )
#        raise
#        cursor.execute(
#            """
#            SELECT
#                customer_id,
#                name,
#                email,
#                account_status
#            FROM dbo.customers
#            WHERE customer_id = ?
#            """,
#            customer_id,
#        )

#        row = cursor.fetchone()

 #       if row is None:
 #           return {
 #               "customer_id": customer_id,
 #               "found": False,
 #           }

 #       return {
 #           "customer_id": row.customer_id,
 #           "found": True,
 #           "name": row.name,
 #           "email": row.email,
 #           "account_status": row.account_status,
 #       }

#    finally:
#        connection.close()

def get_customer(customer_id: str) -> dict:

    logger.info(
        "MCP tool called: get_customer customer_id=%s",
        customer_id,
    )

    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute(
            """
            SELECT
                customer_id,
                name,
                email,
                account_status,
                date_of_birth,
                phone_number
            FROM dbo.customers
            WHERE customer_id = ?
            """,
            customer_id,
        )

        row = cursor.fetchone()

        if row is None:
            return {
                "customer_id": customer_id,
                "found": False,
            }

        date_of_birth = row.date_of_birth
        if hasattr(date_of_birth, "isoformat"):
            date_of_birth = date_of_birth.isoformat()

        return {
            "customer_id": row.customer_id,
            "found": True,
            "name": row.name,
            "email": row.email,
            "account_status": row.account_status,
            "date_of_birth": date_of_birth,
            "phone_number": row.phone_number,
        }

    finally:
        connection.close()

def update_customer(
    ctx: Context,
    customer_id: str,
    name: str | None = None,
    email: str | None = None,
    account_status: str | None = None,
) -> dict:
    """Update a customer's name, email, and/or account_status.

    Supply only the fields that should change. Omitted fields remain unchanged.
    """
    started_at = time.perf_counter()
    invocation_id = (
        f"{ctx.session_id}:{ctx.request_id}"
        if ctx.request_context is not None
        else str(uuid.uuid4())
    )
    requested_values = {
        field: _requested_audit_value(field, value)
        for field, value in (
            ("name", name),
            ("email", email),
            ("account_status", account_status),
        )
        if value is not None
    }
    requested_fields = list(requested_values)

    _log_update_event(
        logging.INFO,
        "tool_invocation_started",
        invocation_id,
        customer_id=customer_id,
    )
    _log_update_event(
        logging.INFO,
        "update_requested",
        invocation_id,
        customer_id=customer_id,
        requested_fields=requested_fields,
        requested_values=requested_values,
    )

    validation_failures = []
    if not customer_id or len(customer_id) > 50:
        validation_failures.append(
            "customer_id must contain between 1 and 50 characters"
        )
    if name is not None and (not name.strip() or len(name) > 200):
        validation_failures.append(
            "name must contain between 1 and 200 characters when supplied"
        )
    if email is not None and (not email.strip() or len(email) > 320):
        validation_failures.append(
            "email must contain between 1 and 320 characters when supplied"
        )
    if account_status is not None and (
        not account_status.strip() or len(account_status) > 50
    ):
        validation_failures.append(
            "account_status must contain between 1 and 50 characters when supplied"
        )
    if not requested_fields:
        validation_failures.append("at least one writable field must be supplied")

    _log_update_event(
        logging.WARNING if validation_failures else logging.INFO,
        "input_validation_completed",
        invocation_id,
        customer_id=customer_id,
        valid=not validation_failures,
        failures=validation_failures,
    )

    def complete(result: dict) -> dict:
        _log_update_event(
            logging.INFO,
            "tool_invocation_completed",
            invocation_id,
            customer_id=customer_id,
            duration_ms=round((time.perf_counter() - started_at) * 1000, 2),
            result=result,
        )
        return result

    if validation_failures:
        return complete({
            "customer_id": customer_id,
            "updated": False,
            "reason": "; ".join(validation_failures),
        })

    connection = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            """
            SELECT
                customer_id,
                name,
                email,
                account_status
            FROM dbo.customers
            WHERE customer_id = ?
            """,
            customer_id,
        )
        before_row = cursor.fetchone()

        _log_update_event(
            logging.INFO,
            "customer_lookup_completed",
            invocation_id,
            customer_id=customer_id,
            found=before_row is not None,
        )

        if before_row is None:
            connection.rollback()
            result = {
                "customer_id": customer_id,
                "updated": False,
                "reason": "Customer not found",
            }
            _log_update_event(
                logging.INFO,
                "customer_write_completed",
                invocation_id,
                customer_id=customer_id,
                write_succeeded=False,
                affected_records=0,
            )
            return complete(result)

        before = _customer_audit_snapshot(before_row)

        cursor.execute(
            """
            UPDATE dbo.customers
            SET
                name = COALESCE(?, name),
                email = COALESCE(?, email),
                account_status = COALESCE(?, account_status)
            WHERE customer_id = ?
            """,
            name,
            email,
            account_status,
            customer_id,
        )

        affected_records = cursor.rowcount
        if affected_records == 0:
            connection.rollback()
            result = {
                "customer_id": customer_id,
                "updated": False,
                "reason": "Customer not found",
            }
            _log_update_event(
                logging.WARNING,
                "customer_write_completed",
                invocation_id,
                customer_id=customer_id,
                write_succeeded=False,
                affected_records=affected_records,
            )
            return complete(result)

        cursor.execute(
            """
            SELECT
                customer_id,
                name,
                email,
                account_status
            FROM dbo.customers
            WHERE customer_id = ?
            """,
            customer_id,
        )
        after_row = cursor.fetchone()
        if after_row is None:
            raise RuntimeError("Updated customer could not be read back")

        connection.commit()

        after = _customer_audit_snapshot(after_row)
        changed_fields = [
            field
            for field in ("name", "email", "account_status")
            if getattr(before_row, field) != getattr(after_row, field)
        ]
        _log_update_event(
            logging.INFO,
            "customer_values_changed",
            invocation_id,
            customer_id=customer_id,
            before=before,
            after=after,
            changed_fields=changed_fields,
        )
        _log_update_event(
            logging.INFO,
            "customer_write_completed",
            invocation_id,
            customer_id=customer_id,
            write_succeeded=True,
            affected_records=affected_records,
        )

        return complete({
            "customer_id": customer_id,
            "updated": True,
        })

    except Exception as error:
        if connection is not None:
            try:
                connection.rollback()
            except Exception:
                logger.exception(json.dumps({
                    "event": "customer_rollback_failed",
                    "tool": "update_customer",
                    "invocation_id": invocation_id,
                    "customer_id": customer_id,
                }, sort_keys=True))
        payload = {
            "event": "tool_invocation_failed",
            "tool": "update_customer",
            "invocation_id": invocation_id,
            "customer_id": customer_id,
            "requested_fields": requested_fields,
            "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
            "exception_type": type(error).__name__,
        }
        logger.exception(json.dumps(payload, sort_keys=True))
        raise

    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                logger.exception(json.dumps({
                    "event": "customer_connection_close_failed",
                    "tool": "update_customer",
                    "invocation_id": invocation_id,
                    "customer_id": customer_id,
                }, sort_keys=True))