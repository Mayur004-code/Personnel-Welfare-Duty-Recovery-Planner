"""Builds all services once and wires their dependencies together."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from authentication.login import AuthService
from database.db_manager import Database
from modules.audit_logs import AuditService
from modules.backup_service import BackupService
from modules.demo_data import DemoDataService
from modules.duty_management import DutyService
from modules.google_sheets import SheetsService
from modules.paper_entry import PaperEntryService
from modules.personnel import PersonnelService
from modules.reports import ReportService
from modules.rest_analysis import AnalysisService
from modules.settings import SettingsService
from modules.users import UserService
from modules.wellbeing import WellbeingService
from modules.welfare_review import WelfareReviewService


@dataclass
class Services:
    db: Database
    audit: AuditService
    settings: SettingsService
    auth: AuthService
    users: UserService
    personnel: PersonnelService
    duty: DutyService
    wellbeing: WellbeingService
    paper: PaperEntryService
    sheets: SheetsService
    analysis: AnalysisService
    reports: ReportService
    backup: BackupService
    demo: DemoDataService
    welfare: WelfareReviewService


def build_services(database_path: Path | str) -> Services:
    db = Database(database_path)
    audit = AuditService(db)
    settings = SettingsService(db, audit)
    duty = DutyService(db, audit, settings)
    wellbeing = WellbeingService(db, audit)
    analysis = AnalysisService(db, audit, settings, duty, wellbeing)
    return Services(
        db=db,
        audit=audit,
        settings=settings,
        auth=AuthService(db, audit, settings),
        users=UserService(db, audit),
        personnel=PersonnelService(db, audit),
        duty=duty,
        wellbeing=wellbeing,
        paper=PaperEntryService(db, audit, wellbeing),
        sheets=SheetsService(db, audit, settings, wellbeing),
        analysis=analysis,
        reports=ReportService(db, audit, duty, wellbeing, analysis),
        backup=BackupService(db, audit),
        demo=DemoDataService(db, audit, settings),
        welfare=WelfareReviewService(db, audit, settings, duty, wellbeing),
    )
