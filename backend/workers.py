"""Rule-based worker proposals (SPEC 6). Pure functions over current facts.

Workers only *propose*; they never write. The engine feeds them current state
read fresh from the DB, so a stale queued evaluation reads fresh facts and may
produce nothing (SPEC 6: "Stale queued evaluations read fresh state").
"""

SUPPORT = "support"
BILLING = "billing"

RESTORE = "restore_access"
SUSPEND = "suspend_access"

INVERSE = {RESTORE: SUSPEND, SUSPEND: RESTORE}

# A worker action's target access status.
TARGET_STATUS = {RESTORE: "active", SUSPEND: "suspended"}


def support_proposal(access_status, case_open, case_eligible):
    """Restore if a qualifying case is open and access is suspended."""
    if case_open and case_eligible and access_status == "suspended":
        return RESTORE
    return None


def billing_proposal(access_status, invoice_overdue):
    """Suspend if an invoice is overdue and access is active."""
    if invoice_overdue and access_status == "active":
        return SUSPEND
    return None
