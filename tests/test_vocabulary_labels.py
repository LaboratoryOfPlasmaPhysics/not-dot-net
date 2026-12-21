"""Choice-list options show a translated label, never their raw code.

Prod's lists were seeded with codes only (`intern`, `theory_&_simulation`), so
every form showed the code in both languages."""

from not_dot_net.backend.vocabularies import (
    StoredVocabulary, VocabulariesConfig, VocabularyTerm,
    ensure_default_term_labels, field_options, vocabularies_config,
)


def _statuses(*terms: VocabularyTerm) -> VocabulariesConfig:
    return VocabulariesConfig(vocabularies={
        "employment_statuses": StoredVocabulary(key="employment_statuses", terms=list(terms)),
    })


async def test_known_codes_get_english_and_french_labels():
    await vocabularies_config.set(_statuses(VocabularyTerm(code="intern")))

    await ensure_default_term_labels()

    assert (await field_options("employment_statuses", "fr")).options == {"intern": "Stagiaire"}
    assert (await field_options("employment_statuses", "en")).options == {"intern": "Intern"}


async def test_a_label_set_by_an_admin_is_kept():
    await vocabularies_config.set(_statuses(
        VocabularyTerm(code="intern", labels={"fr": "Stagiaire M2"}),
        VocabularyTerm(code="custom_status"),
    ))

    await ensure_default_term_labels()

    fr = (await field_options("employment_statuses", "fr")).options
    assert fr == {"intern": "Stagiaire M2", "custom_status": "custom_status"}
    assert (await field_options("employment_statuses", "en")).options["intern"] == "Intern"


async def test_every_seeded_code_has_both_labels():
    """A fresh database must not show raw codes either."""
    from not_dot_net.backend.vocabularies import _SEED_DEFAULTS, ensure_vocabularies_seeded, normalize_code

    await ensure_vocabularies_seeded()
    await ensure_default_term_labels()

    cfg = await vocabularies_config.get()
    unlabelled = [
        (key, term.code)
        for key in _SEED_DEFAULTS
        for term in cfg.vocabularies[key].terms
        if not {"en", "fr"} <= set(term.labels)
    ]
    assert unlabelled == []
    assert normalize_code("Intern") == "intern"
