"""Find people who may already be listed, for the notice on the add form."""

import re
import unicodedata

from .models import PhD

MAX_RESULTS = 6


def name_words(name):
    """Lower-case words of a name, without accents or punctuation."""
    decomposed = unicodedata.normalize("NFKD", name or "")
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.findall(r"\w+", plain.casefold())


def same_last_name(a, b):
    if a == b:
        return True
    # Part of a compound name is enough, but not particles like "de" or "van"
    return any(len(word) > 3 for word in set(a) & set(b))


def find_similar_people(first_name, last_name):
    """People with the same last name and a compatible first name.

    "Fred" matches "Fred Hines" and "F.". If nobody matches that closely, fall
    back to people who share a first initial, which catches some nicknames.
    """
    first, last = name_words(first_name), name_words(last_name)
    if not first or not last:
        return []

    close, same_initial = [], []
    for pk, other_first, other_last in PhD.objects.values_list("pk", "firstName", "lastName"):
        if not same_last_name(last, name_words(other_last)):
            continue
        pairs = [(a, b) for a in first for b in name_words(other_first)]
        if any(a.startswith(b) or b.startswith(a) for a, b in pairs):
            close.append(pk)
        elif any(a[0] == b[0] for a, b in pairs):
            same_initial.append(pk)

    people = PhD.objects.select_related("school").in_bulk((close or same_initial)[:MAX_RESULTS])
    return sorted(people.values(), key=lambda p: (p.lastName, p.firstName))
