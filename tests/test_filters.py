from moodle_sync.filters import Filter, matches


def m(filename="x.pdf", section="Übungen", mimetype="application/pdf", flt=None):
    return matches(filename=filename, section_name=section, mimetype=mimetype,
                   flt=flt or Filter())


def test_all_pdfs_default_accepts_pdf():
    assert m()


def test_all_pdfs_default_rejects_non_pdf():
    assert not m(filename="slides.pptx", mimetype="application/vnd.ms-powerpoint")


def test_pdf_detected_by_extension_when_mimetype_missing():
    assert m(filename="x.pdf", mimetype=None)


def test_pdf_extension_uppercase():
    assert m(filename="X.PDF", mimetype=None)


def test_filename_pattern_matches_substring():
    flt = Filter(filename_patterns=("blatt",))
    assert m(filename="uebungsblatt03.pdf", flt=flt)


def test_filename_pattern_case_insensitive_default():
    flt = Filter(filename_patterns=("BLATT",))
    assert m(filename="übungsblatt03.pdf", flt=flt)


def test_filename_pattern_case_sensitive():
    flt = Filter(filename_patterns=("BLATT",), case_insensitive=False)
    assert not m(filename="übungsblatt03.pdf", flt=flt)


def test_filename_pattern_no_match():
    flt = Filter(filename_patterns=("foo",))
    assert not m(filename="blatt03.pdf", flt=flt)


def test_section_pattern_matches():
    flt = Filter(section_patterns=("Übung",))
    assert m(section="Übungsblätter", flt=flt)


def test_combine_and_requires_both():
    flt = Filter(filename_patterns=("blatt",), section_patterns=("Übung",), combine="and")
    assert m(filename="blatt03.pdf", section="Übung Woche 1", flt=flt)
    assert not m(filename="folien.pdf", section="Übung Woche 1", flt=flt)
    assert not m(filename="blatt03.pdf", section="Vorlesung", flt=flt)


def test_combine_or_either_suffices():
    flt = Filter(filename_patterns=("blatt",), section_patterns=("Übung",), combine="or")
    assert m(filename="blatt03.pdf", section="Vorlesung", flt=flt)
    assert m(filename="folien.pdf", section="Übung", flt=flt)
    assert not m(filename="folien.pdf", section="Vorlesung", flt=flt)


def test_umlaut_casefolded():
    # casefold maps "Ü" -> "ü", which substring-matches.
    flt = Filter(filename_patterns=("Übung",))
    assert m(filename="ÜBUNG_03.pdf", flt=flt)


def test_only_filename_filter_section_irrelevant():
    flt = Filter(filename_patterns=("blatt",))
    assert m(filename="blatt.pdf", section="Anything", flt=flt)
    assert not m(filename="folien.pdf", section="Übung", flt=flt)


def test_require_pdf_false_allows_any():
    flt = Filter(require_pdf=False, filename_patterns=("blatt",))
    assert m(filename="blatt.docx", mimetype="application/msword", flt=flt)
