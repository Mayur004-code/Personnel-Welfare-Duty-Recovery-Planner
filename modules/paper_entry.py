"""Entry of printed questionnaires by the Duty Clerk."""
from __future__ import annotations

from datetime import datetime

from authentication.permissions import Permission
from core import validation
from core.errors import PossibleDuplicate, ValidationError
from modules.base import Service
from modules.wellbeing import SOURCE_PAPER, WellbeingService


class PaperEntryService(Service):
    def __init__(self, db, audit, wellbeing: WellbeingService):
        super().__init__(db, audit)
        self.wellbeing = wellbeing

    def submit(self, session, code: str, submitted_date, submitted_time, ratings: dict,
               comments: str = "", confirm_same_day: bool = False) -> int:
        """Save one paper response.

        Raises PossibleDuplicate if this person already has a response that day; the
        clerk can review it and call again with ``confirm_same_day=True``.
        """
        self._require(session, Permission.PAPER_ENTRY)
        person = self._person_in_scope(session, code, require_active=True)
        submitted = validation.combine(submitted_date, submitted_time, "Questionnaire")
        if submitted > datetime.now():
            raise ValidationError("Questionnaire date and time cannot be in the future.")
        clean_comments = validation.clean_free_text(comments, "Comments")

        same_day = self.wellbeing.same_day_responses(person["id"], submitted.date())
        if same_day and not confirm_same_day and not self.wellbeing.exact_duplicate_exists(person["id"], submitted):
            sources = ", ".join(sorted({item["source"] for item in same_day}))
            raise PossibleDuplicate(
                f"{person['personnel_code']} already has a response on {submitted.date().isoformat()} "
                f"({sources}). Save this one as well? It will be flagged for review."
            )
        response_id = self.wellbeing.save_response(
            person["id"], submitted, SOURCE_PAPER, ratings, clean_comments, session.user_id
        )
        self.audit.record(session, "PAPER_RESPONSE_ENTERED", "wellbeing_response", response_id,
                          details=person["personnel_code"])
        return response_id
