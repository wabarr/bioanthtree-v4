"""Checks the nicknames that anonymous players put on the public leaderboard.

This stops links and the obvious offensive words. It can't catch everything, so
entries can also be hidden or deleted in the admin.
"""

import re
import unicodedata

from django.core.exceptions import ValidationError

MAX_NAME_LENGTH = 20

# Refused anywhere in a word
BLOCKED_PARTS = ("fuck", "nigger", "nigga", "faggot", "hitler", "motherf", "asshole", "arsehole", "cocksuck",
                 "blowjob", "wetback", "raghead", "childporn")

# Refused only as a whole word, because they also turn up inside real names
# (Kinoshita, Nazir, Hancock, Cassidy, Scunthorpe)
BLOCKED_WORDS = {
    "anal", "anus", "arse", "ass", "bastard", "bitch", "bitches", "bollocks", "boner", "boob", "boobs",
    "bullshit", "chink", "clit", "cock", "cocks", "coon", "cum", "cunt", "cunts", "dickhead", "dildo", "dyke",
    "fag", "fags", "gook", "heil", "jizz", "kike", "kkk", "nazi", "nazis", "nude", "nudes", "paki", "pedo",
    "penis", "piss", "porn", "porno", "prick", "pussy", "rape", "raped", "rapist", "retard", "retarded", "sex",
    "sexy", "shit", "shite", "shits", "shitty", "shithead", "slut", "sluts", "spic", "tit", "tits", "titties",
    "tranny", "twat", "vagina", "viagra", "wank", "wanker", "whore", "whores",
}

LOOKALIKES = str.maketrans("013457@$!", "oieastasi")

LINK = re.compile(r"://|\bwww\.|\.(com|net|org|info|biz|io|co|ru|xyz|top|online|site|shop|app|dev|me|ly)\b", re.I)


def clean_name(value):
    """Return the name with invisible characters and spare spaces removed."""
    value = unicodedata.normalize("NFKC", value or "")
    value = "".join(" " if c.isspace() else c for c in value if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join(value.split())


def is_offensive(name):
    plain = "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if not unicodedata.combining(c))
    words = []
    for word in re.findall(r"[^\W_]+(?:[@$!]+[^\W_]+)*|[@$!]+[^\W_]+(?:[@$!]+[^\W_]+)*", plain):
        # leave plain numbers alone, or 455 would read as a word
        words.append(word.translate(LOOKALIKES) if re.search(r"[^\W\d_]", word) else word)
    # join up words spelled out with gaps, such as "a b c"
    for spelled_out in re.findall(r"(?:\b\w\b ?){3,}", " ".join(words)):
        words.append(spelled_out.replace(" ", ""))
    # "aaabc" counts as "abc"
    words += [re.sub(r"(.)\1{2,}", r"\1", word) for word in words]
    return any(word in BLOCKED_WORDS or any(part in word for part in BLOCKED_PARTS) for word in words)


def validate_name(name):
    if len(name) < 2:
        raise ValidationError("Please use a name with at least 2 characters.")
    if len(name) > MAX_NAME_LENGTH:
        raise ValidationError("Please use a name with at most %d characters." % MAX_NAME_LENGTH)
    if not any(c.isalnum() for c in name):
        raise ValidationError("Please include at least one letter or number.")
    if LINK.search(name):
        raise ValidationError("Please don't use web or email addresses.")
    if is_offensive(name):
        raise ValidationError("Please choose a different name.")
