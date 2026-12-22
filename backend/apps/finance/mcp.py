"""MCP tools and query collections for worker claims and ticket expenses."""

import base64
import io
import json
import logging
import random
import re

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from mcp.types import CallToolResult, ImageContent, TextContent
from mcp_server import MCPToolset, ModelQueryToolset
from pydantic import BaseModel, Field

from apps.common.mcp_utils import get_scoped_tickets_queryset, require_mcp_user
from apps.finance.models import Expense, WorkerClaim
from apps.stores.models import Store
from apps.finance.services import create_audit_event

# Only bundles in this status may have their expense remarks rewritten through MCP.
REMARK_EDITABLE_BUNDLE_STATUS = "Draft"
logger = logging.getLogger(__name__)

# Remarks should be short and meaningful, not a paragraph.
MAX_REMARK_LENGTH = 200

# Bill images sent to the LLM are downscaled to keep the tool result small but readable.
MAX_BILLS_PER_EXPENSE = 3
BILL_MAX_SIDE_PX = 1600
BILL_JPEG_QUALITY = 80

# Ticket work order numbers such as FH1-221026-0939A or MH2-251026-1225P must not appear in remarks.
WORK_ORDER_PATTERN = re.compile(r"\b[A-Z]{1,4}\d{0,3}-\d{6}-\d{3,5}[A-Z]?\b", re.IGNORECASE)

_BUNDLE_EDITOR_ROLES = {
    "administrator",
    "admin",
    "office administrator",
    "office admin",
    "finance",
    "accountant",
    "accounts",
}


class ExpenseRemarkUpdate(BaseModel):
    """One remark change for an expense in the bundle."""

    expense_id: int = Field(description="ID of an expense that belongs to the bundle.")
    remarks: str = Field(description="New remark text for this expense.")


def _can_view_all_finance(user) -> bool:
    if getattr(user, "is_superuser", False) or getattr(user, "is_staff", False):
        return True
    role_name = (
        user.role.role_name.lower().strip()
        if hasattr(user, "role") and user.role and user.role.role_name
        else ""
    )
    groups_lower = {g.lower().strip() for g in user.groups.values_list("name", flat=True)}
    admin_roles = {
        "management",
        "management team",
        "administrator",
        "admin",
        "office administrator",
        "office admin",
        "finance",
        "accountant",
        "accounts",
        "auditor",
    }
    if role_name in admin_roles or (groups_lower & admin_roles):
        return True
    return any(
        user.has_perm(p)
        for p in (
            "finance.approve_workerclaim",
            "finance.view_workerclaim",
            "finance.change_workerclaim",
            "finance.view_expense",
            "finance.approve_expense",
        )
    )


def _scoped_claims_queryset(user):
    qs = WorkerClaim.objects.select_related("worker", "ticket", "approved_by")
    if _can_view_all_finance(user):
        return qs
    return qs.filter(Q(worker=user) | Q(submitted_by=user)).distinct()


def _scoped_expenses_queryset(user):
    qs = Expense.objects.select_related("worker", "ticket", "expense_type", "responsible_store")
    if _can_view_all_finance(user):
        return qs
    return qs.filter(Q(worker=user) | Q(added_by=user)).distinct()


def _bundle_edit_denial_reason(user, bundle) -> str | None:
    """Return why `user` may not edit expense remarks on `bundle`, or None if allowed."""
    role_name = (
        user.role.role_name.lower().strip()
        if hasattr(user, "role") and user.role and user.role.role_name
        else ""
    )
    groups_lower = {g.lower().strip() for g in user.groups.values_list("name", flat=True)}

    if getattr(user, "is_superuser", False) or getattr(user, "is_staff", False):
        return None
    if role_name in ("management", "management team") or "management" in groups_lower:
        return "Management role is view-only."
    if bundle.worker_id == user.pk or bundle.submitted_by_id == user.pk:
        return None
    if role_name in _BUNDLE_EDITOR_ROLES or (groups_lower & _BUNDLE_EDITOR_ROLES):
        return None
    if any(
        user.has_perm(p)
        for p in ("finance.edit_bundle", "finance.change_workerclaim", "finance.create_bundle")
    ):
        return None
    return "You do not have permission to edit this bundle."


def _get_bundle(bundle_id) -> WorkerClaim:
    key = str(bundle_id).strip().lstrip("#")
    if not key.isdigit():
        raise ValueError(f"Invalid bundle id '{bundle_id}'. Provide the numeric bundle id.")
    bundle = WorkerClaim.objects.select_related("worker").filter(claim_id=int(key)).first()
    if bundle is None:
        raise ValueError(f"Bundle #{key} not found.")
    return bundle


def _bundle_not_editable_reason(user, bundle) -> str | None:
    denial = _bundle_edit_denial_reason(user, bundle)
    if denial:
        return denial
    if bundle.status != REMARK_EDITABLE_BUNDLE_STATUS:
        return (
            f"Bundle #{bundle.claim_id} is in '{bundle.status}' status. Expense remarks can "
            f"only be updated while the bundle is in '{REMARK_EDITABLE_BUNDLE_STATUS}'."
        )
    return None


def _normal_case_place(name: str) -> str:
    """'COSTO KTN' -> 'Costo Ktn', 'JAHRA-2' -> 'Jahra-2', 'JLEEB 2' -> 'Jleeb 2'."""
    return re.sub(r"[A-Za-z]+", lambda m: m.group(0).capitalize(), name.strip())


def _expense_location(expense) -> str | None:
    store = expense.responsible_store or (expense.ticket.store if expense.ticket else None)
    return _normal_case_place(store.store_name) if store and store.store_name else None


def _clean_remark_text(text: str, place_names: list[str]) -> str:
    """
    Make the remark read like a plain remark: no markdown (bold/italic/backticks),
    single spaces, and every known store/location name in normal case instead of ALL CAPS.
    """
    text = re.sub(r"(\*\*|__|\*|`)", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    for name in place_names:
        if not name:
            continue
        text = re.sub(
            rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])",
            _normal_case_place(name),
            text,
            flags=re.IGNORECASE,
        )
    return text


def _lower_first(text: str) -> str:
    """Lower-case the first letter unless the first word is an acronym/code (PVC, R404a, T5, AC)."""
    first_word = text.split(" ", 1)[0]
    if len(first_word) > 1 and (first_word[1:2].isupper() or any(ch.isdigit() for ch in first_word)):
        return text
    return text[:1].lower() + text[1:]


# Ways to place the location; rotated so remarks in one bundle do not all look the same.
_LOCATION_PLACEMENTS = ("start", "middle", "end_at", "middle", "start_in", "end_at")


def _reposition_trailing_location(text: str, location: str | None, variant: int) -> str:
    """
    If the remark ends with " - LOCATION" (or ", LOCATION" / ": LOCATION"), move the location
    to another position in the sentence. Other remarks are returned unchanged.
    """
    if not location:
        return text
    match = re.search(rf"\s*[-–—,:|]\s*{re.escape(location)}\s*\.?\s*$", text, re.IGNORECASE)
    if not match or match.start() == 0:
        return text
    body = text[: match.start()].strip().rstrip(".,;:-")
    loc = text[match.start():].strip(" -–—,:|.")  # keep the location's original spelling

    for offset in range(len(_LOCATION_PLACEMENTS)):
        style = _LOCATION_PLACEMENTS[(variant + offset) % len(_LOCATION_PLACEMENTS)]
        if style == "middle":
            head, sep, tail = body.partition(" for ")
            if not sep:
                continue  # no " for " to anchor on; try the next style
            candidate = f"{head} at {loc} for {tail}"
        elif style == "start":
            candidate = f"At {loc}, {_lower_first(body)}"
        elif style == "start_in":
            candidate = f"In {loc}, {_lower_first(body)}"
        else:  # end_at
            candidate = f"{body} at {loc}"
        if len(candidate) <= MAX_REMARK_LENGTH:
            return candidate
    return text


def _is_material_expense(expense) -> bool:
    etype = expense.expense_type
    names = [etype.expense_name if etype else "", etype.parent.expense_name if etype and etype.parent else ""]
    return any("material" in (n or "").lower() for n in names)


def _get_accessible_expense(user, expense_id) -> Expense:
    """Return the expense if the user may see it (own/finance scope, or via a bundle they can edit)."""
    key = str(expense_id).strip().lstrip("#")
    if not key.isdigit():
        raise ValueError(f"Invalid expense id '{expense_id}'.")
    expense = (
        Expense.objects.select_related("expense_type", "expense_type__parent", "claim", "responsible_store", "ticket__store", "ticket__nature")
        .filter(expense_id=int(key))
        .first()
    )
    if expense is not None:
        if _scoped_expenses_queryset(user).filter(expense_id=expense.expense_id).exists():
            return expense
        if expense.claim and _bundle_edit_denial_reason(user, expense.claim) is None:
            return expense
    raise ValueError(f"Expense #{key} not found or not accessible.")


def _load_bill_image(media) -> ImageContent:
    """Read a receipt from storage, apply EXIF/UI rotation, downscale and return it as JPEG image content."""
    from PIL import Image, ImageOps

    with media.file_url.open("rb") as fh:
        img = Image.open(io.BytesIO(fh.read()))
        img.load()
    img = ImageOps.exif_transpose(img)
    if media.rotation:
        # UI rotation is clockwise degrees; PIL rotates counter-clockwise.
        img = img.rotate(-int(media.rotation), expand=True)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((BILL_MAX_SIDE_PX, BILL_MAX_SIDE_PX))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=BILL_JPEG_QUALITY, optimize=True)
    return ImageContent(type="image", data=base64.b64encode(buf.getvalue()).decode(), mimeType="image/jpeg")


class WorkerClaimQueryToolset(ModelQueryToolset):
    model = WorkerClaim
    fields = [
        "claim_id",
        "ticket",
        "claim_date",
        "total_claimed_amount",
        "status",
        "period_from",
        "period_to",
    ]

    def get_queryset(self):
        user = require_mcp_user(self.request)
        return _scoped_claims_queryset(user)


class ExpenseQueryToolset(ModelQueryToolset):
    model = Expense
    fields = [
        "expense_id",
        "ticket",
        "amount",
        "expense_date",
        "approved",
        "responsible_store",
        "is_claimed",
        "claim",
        "is_paid",
    ]

    def get_queryset(self):
        user = require_mcp_user(self.request)
        return _scoped_expenses_queryset(user)


class FinanceTools(MCPToolset):
    """Role-scoped tools for summarizing worker claims and viewing ticket expenses."""

    def get_claims_summary(
        self,
        status: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict:
        """
        Summarize worker claims (count and total claimed amount grouped by status)
        within the authenticated user's finance scope.
        """
        user = require_mcp_user(self.request)
        qs = _scoped_claims_queryset(user)
        if status:
            qs = qs.filter(status__iexact=status.strip())
        if from_date:
            qs = qs.filter(claim_date__date__gte=from_date.strip())
        if to_date:
            qs = qs.filter(claim_date__date__lte=to_date.strip())

        breakdown = list(
            qs.values("status")
            .annotate(count=Count("claim_id"), total_amount=Sum("total_claimed_amount"))
            .order_by("status")
        )
        totals = qs.aggregate(
            total_claims=Count("claim_id"),
            grand_total=Sum("total_claimed_amount"),
        )
        return {
            "total_claims": totals["total_claims"] or 0,
            "grand_total_amount": float(totals["grand_total"] or 0),
            "by_status": [
                {
                    "status": row["status"],
                    "count": row["count"],
                    "total_amount": float(row["total_amount"] or 0),
                }
                for row in breakdown
            ],
        }

    def list_ticket_expenses(self, ticket_id_or_work_order: str) -> dict:
        """
        List expenses recorded against a ticket visible to the authenticated user.
        """
        user = require_mcp_user(self.request)
        key = str(ticket_id_or_work_order).strip()
        ticket_qs = get_scoped_tickets_queryset(user)
        if key.isdigit():
            ticket = ticket_qs.filter(Q(ticket_id=int(key)) | Q(work_order_no__iexact=key)).first()
        else:
            ticket = ticket_qs.filter(work_order_no__iexact=key).first()
        if ticket is None:
            raise ValueError(f"Ticket '{ticket_id_or_work_order}' not found or not accessible.")

        if not _can_view_all_finance(user) and not user.has_perm("maintenance.can_view_expance_for_ticket"):
            exp_qs = _scoped_expenses_queryset(user).filter(ticket=ticket)
        else:
            exp_qs = Expense.objects.select_related(
                "worker", "expense_type", "responsible_store"
            ).filter(ticket=ticket)

        expenses = [
            {
                "expense_id": e.expense_id,
                "expense_type": e.expense_type.expense_name if e.expense_type else None,
                "worker": e.worker.full_name or e.worker.username,
                "amount": float(e.amount),
                "expense_date": e.expense_date.isoformat() if e.expense_date else None,
                "approved": e.approved,
                "is_claimed": e.is_claimed,
                "is_paid": e.is_paid,
                "remarks": e.remarks,
            }
            for e in exp_qs.order_by("-expense_date")
        ]
        return {
            "ticket_id": ticket.ticket_id,
            "work_order_no": ticket.work_order_no,
            "count": len(expenses),
            "total_amount": sum(x["amount"] for x in expenses),
            "expenses": expenses,
        }

    def get_bundle_expenses_for_remarks(self, bundle_id: str) -> dict:
        """
        Load every expense in a claim bundle, with the context needed to write proper
        remarks: expense type and its remark template, amount, date, ticket work order,
        title, description, work nature and store/location.

        Use this first when the user asks to fill in or fix expense remarks for a bundle.
        If the user has not given a bundle id, ask them for it. Check `editable`: remarks
        can only be changed while the bundle is in Draft status and the user may edit it.
        Then write one remark per expense and send them with bulk_update_expense_remarks.

        Remark style: one clear, meaningful sentence (max 200 characters) that says
        what was bought or paid for, what work it was for, and the location. The work
        is taken from `ticket_title`, `ticket_description` and `work_nature`.
        Place the location wherever it reads naturally and vary it between remarks;
        do not always put it at the end or use the same pattern for every expense.
        Write it as a plain remark in normal sentence case: place names like
        "Fahaheel" or "Costo Ktn", not ALL CAPS; no bold, markdown, labels or brackets.
        Examples:
          "PVC pipe and elbow fittings purchased for the hot food wash basin leakage repair at Fahaheel"
          "At Salmiya, water pump 1HP bought to restore the chiller water line"
          "Copper wire and breaker at Fahaheel for the bakery DB board fault"
          "Taxi fare from Jahra to Fahaheel for the AC servicing visit"
        No amounts, no dates, no filler words.

        Keep the key details from `current_remarks`: the new remark improves the old
        one, it must not lose information. Always carry over travel routes ("from X to
        Y", e.g. "Taxi fare from Fahaheel to Salmiya for pump repair"), place or store
        names, item names/sizes, and the names of people, vendors or vehicles. Fix
        spelling ("Metrials" -> "Materials") but keep the meaning. If the old remark is
        already clear and complete, leave that expense out of the update. Never put the ticket/work order number (e.g. MH2-251026-1225P) in a
        remark: use the location name instead. When an expense type has a
        `remark_template`, follow it and replace {LOCATION} with the location name.

        Material purchases (`is_material` true): name the most expensive item on the
        bill and what work it was for, e.g. "Water pump 1HP bought at Fahaheel for the
        chiller water line work". If the current remark does not say what
        the item was, or anything is unclear, call get_expense_bill with the expense id
        to read the bill first (`has_bill` tells you if one was uploaded).
        """
        user = require_mcp_user(self.request)
        bundle = _get_bundle(bundle_id)
        denial = _bundle_edit_denial_reason(user, bundle)
        if denial and not _can_view_all_finance(user):
            # Do not reveal bundles the user cannot see.
            raise ValueError(f"Bundle #{bundle.claim_id} not found or not accessible.")

        not_editable_reason = _bundle_not_editable_reason(user, bundle)
        expenses_qs = (
            Expense.objects.filter(claim=bundle)
            .select_related(
                "expense_type",
                "expense_type__parent",
                "worker",
                "responsible_store",
                "ticket",
                "ticket__store",
                "ticket__nature",
            )
            .annotate(bill_count=Count("receipts"))
            .order_by("expense_date", "expense_id")
        )

        expenses = []
        for e in expenses_qs:
            ticket = e.ticket
            store = e.responsible_store or (ticket.store if ticket else None)
            etype = e.expense_type
            expenses.append(
                {
                    "expense_id": e.expense_id,
                    "expense_type": etype.expense_name if etype else None,
                    "expense_category": etype.parent.expense_name if etype and etype.parent else None,
                    "is_material": _is_material_expense(e),
                    "has_bill": e.bill_count > 0,
                    "remark_template": (
                        etype.default_fill_template
                        if etype and etype.default_fill and etype.default_fill_template
                        else None
                    ),
                    "amount": float(e.amount),
                    "expense_date": e.expense_date.isoformat() if e.expense_date else None,
                    "worker": e.worker.full_name or e.worker.username,
                    "location": _normal_case_place(store.store_name) if store else None,
                    "ticket_title": ticket.title if ticket else None,
                    "ticket_description": ticket.description if ticket else None,
                    "work_nature": ticket.nature.nature_name if ticket and ticket.nature else None,
                    "current_remarks": e.remarks or "",
                }
            )

        return {
            "bundle_id": bundle.claim_id,
            "status": bundle.status,
            "worker": bundle.worker.full_name or bundle.worker.username,
            "editable": not_editable_reason is None,
            "not_editable_reason": not_editable_reason,
            "expense_count": len(expenses),
            "missing_remarks_count": sum(1 for x in expenses if not x["current_remarks"].strip()),
            "expenses": expenses,
        }

    def get_expense_bill(self, expense_id: str) -> CallToolResult:
        """
        Show the uploaded bill/receipt image(s) of one expense, to clarify what was
        bought when the expense or its remark is unclear. Read the bill and, for
        material purchases, find the most expensive item to use in the remark
        (item name plus a key size/spec if useful, e.g. "Water pump 1HP").
        Write one clear sentence (max 200 characters) with the item, the work it was
        for (from the ticket title/description returned here) and the location placed
        wherever it reads naturally, not always at the end. Keep the key details
        already in `current_remarks` (from/to locations, names, item details).
        Returns the expense details followed by up to 3 bill images.
        """
        user = require_mcp_user(self.request)
        expense = _get_accessible_expense(user, expense_id)
        store = expense.responsible_store or (expense.ticket.store if expense.ticket else None)
        bills = list(expense.receipts.order_by("uploaded_date", "media_id")[:MAX_BILLS_PER_EXPENSE])

        images = []
        problems = []
        for media in bills:
            try:
                images.append(_load_bill_image(media))
            except FileNotFoundError:
                problems.append(f"Bill '{media.file_name}' (media #{media.media_id}) file is missing from storage.")
            except Exception:
                logger.exception("Could not load bill media #%s for expense #%s", media.media_id, expense.expense_id)
                problems.append(f"Bill '{media.file_name}' (media #{media.media_id}) could not be read as an image.")

        info = {
            "expense_id": expense.expense_id,
            "bundle_id": expense.claim_id,
            "expense_type": expense.expense_type.expense_name if expense.expense_type else None,
            "is_material": _is_material_expense(expense),
            "amount": float(expense.amount),
            "location": _normal_case_place(store.store_name) if store else None,
            "ticket_title": expense.ticket.title if expense.ticket else None,
            "ticket_description": expense.ticket.description if expense.ticket else None,
            "work_nature": expense.ticket.nature.nature_name if expense.ticket and expense.ticket.nature else None,
            "current_remarks": expense.remarks or "",
            "bill_count": expense.receipts.count(),
            "bills_shown": len(images),
            "problems": problems,
        }
        if not bills:
            info["note"] = "No bill was uploaded for this expense. Write the remark from the expense type and ticket details."
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(info, indent=2)), *images])

    def bulk_update_expense_remarks(self, bundle_id: str, updates: list[ExpenseRemarkUpdate]) -> dict:
        """
        Update the remarks of several expenses in one Draft claim bundle. Only the
        remarks field changes; amounts, types and approval state stay as they are.

        Call get_bundle_expenses_for_remarks first to read the expenses and write the
        remarks. The whole call is refused if the bundle is not in Draft status or the
        user may not edit it. Individual expenses are skipped when they are not in the
        bundle, are listed twice, have an empty or too-long remark, contain a ticket/work
        order number (use the location name instead), or already have the same remark.
        Each new remark must keep the key details of the old one (from/to locations,
        names, item details). A remark ending in " - LOCATION" is rewritten by the
        server to place the location elsewhere, so the saved text can differ from what
        you sent: show the user `old_remarks` and the returned `remarks` (the saved text)
        for each updated expense, and always report `not_updated`: each expense id with its reason.
        """
        user = require_mcp_user(self.request)
        if not updates:
            raise ValueError("No remark updates were provided.")

        updated = []
        not_updated = []

        with transaction.atomic():
            # Lock the bundle so it cannot be submitted while remarks are being written.
            bundle = WorkerClaim.objects.select_for_update().filter(
                claim_id=_get_bundle(bundle_id).claim_id
            ).first()
            reason = _bundle_not_editable_reason(user, bundle)
            if reason:
                raise PermissionError(reason)

            bundle_expenses = {
                e.expense_id: e
                for e in Expense.objects.select_for_update().filter(claim=bundle)
            }
            # Locations come from a separate, unlocked query (FOR UPDATE cannot span outer joins).
            locations = {
                e.expense_id: _expense_location(e)
                for e in Expense.objects.filter(claim=bundle).select_related("responsible_store", "ticket__store")
            }
            seen = set()
            placement_variant = random.randrange(len(_LOCATION_PLACEMENTS))
            # Longest first so "Costo Ktn" is fixed before a shorter name inside it.
            place_names = sorted(
                {n for n in Store.objects.values_list("store_name", flat=True) if n and n.strip()},
                key=len,
                reverse=True,
            )

            for item in updates:
                expense_id = item.expense_id
                text = _clean_remark_text(item.remarks or "", place_names)

                if expense_id in seen:
                    not_updated.append({"expense_id": expense_id, "reason": "Listed more than once in this request; only the first entry was used."})
                    continue
                seen.add(expense_id)

                expense = bundle_expenses.get(expense_id)
                if expense is None:
                    not_updated.append({"expense_id": expense_id, "reason": f"Expense is not part of bundle #{bundle.claim_id}."})
                    continue
                if not text:
                    not_updated.append({"expense_id": expense_id, "reason": "Remark is empty."})
                    continue
                if len(text) > MAX_REMARK_LENGTH:
                    not_updated.append({"expense_id": expense_id, "reason": f"Remark is longer than {MAX_REMARK_LENGTH} characters; keep it short."})
                    continue
                if WORK_ORDER_PATTERN.search(text):
                    not_updated.append({"expense_id": expense_id, "reason": "Remark contains a ticket number; use the location name instead."})
                    continue
                repositioned = _reposition_trailing_location(text, locations.get(expense_id), placement_variant)
                if repositioned != text:
                    text = repositioned
                    placement_variant += 1
                old_text = expense.remarks or ""
                if old_text.strip() == text:
                    not_updated.append({"expense_id": expense_id, "reason": "Remark is unchanged."})
                    continue

                # Keep the human-written original: only record it the first time the AI rewrites
                # this expense (a second AI pass must not overwrite it with an AI remark).
                if not expense.is_ai_remark or expense.ref_remark is None:
                    expense.ref_remark = old_text
                expense.remarks = text
                expense.is_ai_remark = True
                expense.ai_remark_at = timezone.now()
                expense.save(update_fields=["remarks", "is_ai_remark", "ref_remark", "ai_remark_at"])
                create_audit_event(
                    "Expense",
                    expense_id,
                    "EXPENSE_REMARKS_UPDATED_VIA_AI",
                    actor=user,
                    payload={"bundle_id": bundle.claim_id, "old_remarks": old_text, "new_remarks": text},
                )
                updated.append({"expense_id": expense_id, "old_remarks": old_text, "remarks": text})

            untouched = [eid for eid in bundle_expenses if eid not in seen]

        return {
            "bundle_id": bundle.claim_id,
            "updated_count": len(updated),
            "not_updated_count": len(not_updated),
            "updated": updated,
            "not_updated": not_updated,
            "expenses_in_bundle_not_in_request": untouched,
        }
