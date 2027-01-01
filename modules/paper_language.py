"""Display-only Paper Entry translations. Stored question keys/ratings never change."""
from __future__ import annotations

from core.errors import ValidationError
from database.schema import DEFAULT_QUESTIONS

ENGLISH = 'English'
HINDI = 'हिंदी (Hindi)'
LANGUAGES = (ENGLISH, HINDI)
HINDI_FONT_FAMILIES = ('Nirmala UI', 'Mangal', 'Noto Sans Devanagari', 'Arial Unicode MS', 'Segoe UI')

# Approved by the user before implementation. Tuple order: question, rating 1, rating 5.
HINDI_QUESTIONS = {
    'sleep': ('आपकी नींद की गुणवत्ता कैसी थी?', 'बहुत खराब', 'बहुत अच्छी'),
    'fatigue': ('आपको कितनी थकान महसूस हो रही है?', 'बिल्कुल नहीं', 'बहुत अधिक'),
    'stress': ('इस समय आप अपने तनाव के स्तर को कैसे आँकेंगे?', 'बहुत कम', 'बहुत अधिक'),
    'energy': ('आप अपनी ऊर्जा के स्तर को कैसे आँकेंगे?', 'बहुत कम', 'बहुत अधिक'),
    'wellbeing': ('आज आप कुल मिलाकर कैसा महसूस कर रहे हैं?', 'बहुत खराब', 'बहुत अच्छा'),
}
_DEFAULT_WORDING = {q[0]: (q[2], q[3], q[4]) for q in DEFAULT_QUESTIONS}

TEXT = {
    ENGLISH: {
        'personnel': 'Personnel ID', 'date': 'Questionnaire date', 'time': 'Time',
        'instructions': 'Choose a rating for each question, or click a blank area and press keys 1-5 to answer in order.',
        'comments': 'Comments (optional)', 'privacy': 'Do not record locations, routes or operational details.',
        'save': 'Save response', 'clear': 'Clear form', 'print': 'Print blank form (PDF)',
        'export_title': 'Save blank questionnaire', 'exported': 'Blank questionnaire saved.',
        'saved': 'Paper response saved for {code}.', 'duplicate': 'Possible duplicate',
        'not_saved': 'Not saved. Check the date or the paper form.',
        'picker_hint': 'Type a Personnel ID, for example P-1001', 'inactive': '⚠ This person is inactive',
        'not_found': 'No matching record yet', 'found': 'Record found',
        'custom_notice': '',
    },
    HINDI: {
        'personnel': 'कार्मिक आईडी', 'date': 'प्रश्नावली की तारीख', 'time': 'समय',
        'instructions': 'हर प्रश्न के लिए एक अंक चुनें। या किसी खाली जगह पर क्लिक करके 1-5 कुंजियों से क्रमवार उत्तर दें।',
        'comments': 'टिप्पणी (वैकल्पिक)', 'privacy': 'स्थान, मार्ग या परिचालन संबंधी विवरण न लिखें।',
        'save': 'उत्तर सहेजें', 'clear': 'फ़ॉर्म साफ़ करें', 'print': 'खाली फ़ॉर्म (PDF)',
        'export_title': 'खाली प्रश्नावली सहेजें', 'exported': 'खाली प्रश्नावली सहेजी गई।',
        'saved': '{code} के लिए कागज़ी प्रश्नावली का उत्तर सहेजा गया।', 'duplicate': 'संभावित दोहराव',
        'not_saved': 'उत्तर नहीं सहेजा गया। तारीख या कागज़ी फ़ॉर्म जाँचें।',
        'picker_hint': 'कार्मिक आईडी लिखें, जैसे P-1001', 'inactive': '⚠ यह कार्मिक निष्क्रिय है',
        'not_found': 'अभी कोई मेल खाता रिकॉर्ड नहीं मिला', 'found': 'रिकॉर्ड मिल गया',
        'custom_notice': 'कुछ प्रश्नों का पाठ सेटिंग्स में बदला गया है। उनका अनुवाद उपलब्ध न होने के कारण मूल अंग्रेज़ी पाठ दिखाया गया है।',
    },
}


def validate_language(language: str) -> str:
    if language not in LANGUAGES:
        raise ValidationError('Choose English or हिंदी (Hindi).')
    return language


def localized_questions(questions: list[dict], language: str) -> list[dict]:
    """Never guess a translation of administrator-customized wording/scale labels.

    English is an exact copy of the configured wording. Unrecognized/customized
    questions stay in their original language, with a visible notice in Hindi mode.
    Neither the input dictionaries nor SQLite records are modified.
    """
    validate_language(language)
    result = []
    for question in questions:
        row = dict(question)
        current = tuple(question[k] for k in ('question_text', 'low_label', 'high_label'))
        translated = HINDI_QUESTIONS.get(question['key'])
        row['translation_available'] = bool(translated and current == _DEFAULT_WORDING.get(question['key']))
        if language == HINDI and row['translation_available']:
            row.update(zip(('question_text', 'low_label', 'high_label'), translated))
        result.append(row)
    return result


def hindi_font_family(available) -> str:
    names = {name.casefold(): name for name in available}
    return next((names[name.casefold()] for name in HINDI_FONT_FAMILIES if name.casefold() in names), 'TkDefaultFont')
