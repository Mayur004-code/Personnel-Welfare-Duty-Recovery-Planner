"""Display-only language mappings, unchanged scoring and blank PDF support."""
from __future__ import annotations

import copy
import sys

import pytest
from pypdf import PdfReader

from core.errors import PermissionDenied, ValidationError
from database.schema import DEFAULT_QUESTIONS
from modules.calculations import HIGHER_IS_BETTER, QUESTION_KEYS, concern_score
from modules.paper_language import (ENGLISH, HINDI, HINDI_QUESTIONS, TEXT,
                                    hindi_font_family, localized_questions)


def default_questions():
    return [dict(key=q[0], display_order=q[1], question_text=q[2], low_label=q[3], high_label=q[4])
            for q in DEFAULT_QUESTIONS]


@pytest.mark.parametrize('language', [ENGLISH, HINDI])
def test_language_is_only_a_display_copy(language):
    questions = default_questions()
    original = copy.deepcopy(questions)
    translated = localized_questions(questions, language)
    assert questions == original and translated is not questions
    assert [q['key'] for q in translated] == list(QUESTION_KEYS)
    assert [q['display_order'] for q in translated] == [1, 2, 3, 4, 5]
    if language == ENGLISH:
        for q, old in zip(translated, original):
            assert (q['question_text'], q['low_label'], q['high_label']) == (old['question_text'], old['low_label'], old['high_label'])


@pytest.mark.parametrize('key', QUESTION_KEYS)
def test_exact_five_hindi_translations_and_scoring_direction(key):
    questions = {q['key']: q for q in localized_questions(default_questions(), HINDI)}
    question = questions[key]
    assert (question['question_text'], question['low_label'], question['high_label']) == HINDI_QUESTIONS[key]
    assert any('\u0900' <= ch <= '\u097f' for ch in question['question_text'])
    baseline = dict.fromkeys(QUESTION_KEYS, 3)
    change = concern_score({**baseline, key: 5}) - concern_score({**baseline, key: 1})
    assert (change < 0) == HIGHER_IS_BETTER[key]


@pytest.mark.parametrize('field,value', [('question_text', 'Custom sleep question?'),
                                       ('low_label', 'Custom lower answer'), ('high_label', 'Custom higher answer')])
def test_custom_wording_does_not_get_an_inaccurate_translation(field, value):
    questions = default_questions()
    questions[0][field] = value
    localized = localized_questions(questions, HINDI)
    assert localized[0][field] == value and not localized[0]['translation_available']
    assert localized[0]['question_text'] == questions[0]['question_text']
    assert all(q['translation_available'] for q in localized[1:])


def test_unknown_language_is_rejected():
    with pytest.raises(ValidationError):
        localized_questions(default_questions(), 'Other')


@pytest.mark.parametrize('fonts,expected', [(['Segoe UI', 'Nirmala UI'], 'Nirmala UI'),
    (['Mangal', 'Segoe UI'], 'Mangal'), (['Noto Sans Devanagari'], 'Noto Sans Devanagari'),
    (['Segoe UI'], 'Segoe UI'), ([], 'TkDefaultFont')])
def test_available_unicode_font_and_fallback(fonts, expected):
    assert hindi_font_family(fonts) == expected


def test_all_localized_form_labels_are_available():
    assert TEXT[ENGLISH].keys() == TEXT[HINDI].keys()
    assert all(value for key, value in TEXT[HINDI].items())


def test_english_blank_pdf_keeps_original_and_configured_wording(services, admin, clerk, tmp_path):
    services.wellbeing.update_question(admin, 'sleep', 'My exact sleep wording?', 'Poor sleep', 'Good sleep')
    path = services.reports.export_blank_questionnaire(clerk, str(tmp_path/'english.pdf'), services.wellbeing.questions())
    text = '\n'.join(p.extract_text() for p in PdfReader(path).pages)
    assert 'My exact sleep wording?' in text and 'Poor sleep' in text and 'Good sleep' in text
    assert 'Complete at the end of your shift' in text


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows complex-script print renderer')
def test_hindi_blank_pdf_is_printable_and_does_not_change_records(services, clerk, person, tmp_path):
    import pypdfium2 as pdfium
    before = services.wellbeing.questions()
    path = services.reports.export_blank_questionnaire(clerk, str(tmp_path/'hindi.pdf'), before, language=HINDI)
    reader = PdfReader(path)
    assert len(reader.pages) == 1
    assert 'Hindi' in reader.metadata.title
    # The page image retains Windows' actual shaped glyph output.
    doc = pdfium.PdfDocument(str(path))
    rendered = doc[0].render(scale=1).to_pil().convert('L')
    assert sum(count for count, color in rendered.getcolors(256) if color < 128) > 5000
    assert len(reader.pages[0].images) == 1
    doc.close()
    assert services.wellbeing.questions() == before
    assert services.db.scalar('SELECT COUNT(*) FROM wellbeing_responses') == 0
    assert services.db.scalar("SELECT COUNT(*) FROM audit_logs WHERE action='BLANK_QUESTIONNAIRE_EXPORTED'") == 1


def test_invalid_export_language_does_not_write_file(services, clerk, tmp_path):
    path = tmp_path/'bad.pdf'
    with pytest.raises(ValidationError):
        services.reports.export_blank_questionnaire(clerk, str(path), services.wellbeing.questions(), language='Other')
    assert not path.exists()


def test_blank_export_keeps_existing_permission_check(services, admin, tmp_path):
    from dataclasses import replace
    session = replace(admin, permissions=frozenset())
    with pytest.raises(PermissionDenied):
        services.reports.export_blank_questionnaire(session, str(tmp_path/'no.pdf'), services.wellbeing.questions(), language=HINDI)
