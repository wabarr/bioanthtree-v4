"""Builds quiz questions from the database.

Every question is worked out from the current records when a round starts, then
stored with the round, so later edits to the database can't change a question
someone is in the middle of. A question type returns None when the data can't
support a clear answer (a tie for first place, too few records), and the round
is filled with other types instead.
"""

import random
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher

from .models import PhD, school, specialization

ROUND_LENGTH = 10
OPTIONS = 4

EARLIEST_YEAR = 1800      # anything before this is a typo
KNOWN_STUDENTS = 3        # someone needs this many students to be asked about by name
BIG_NAME_STUDENTS = 8     # ...and this many to count as a big name in the Hooton question
HOOTON = "Earnest Hooton"
MIN_SCHOOL_PHDS = 15      # same cut-off as the trends page
MIN_SPECIALISTS = 50      # below this, an average says little
CLEAR_LEAD = 1.1          # the right answer must beat the wrong ones by 10%

# What a wrong answer is greeted with. Each question in a round gets a different one.
WRONG_MESSAGES = ["Not quite", "Close, but no", "Not this time", "Good guess, but no", "Nope", "Afraid not",
                  "That's not it", "Wrong branch of the tree", "Sorry, no", "Unfortunately not"]


def plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def school_key(name):
    """Reduce a school name to its distinctive words, to spot duplicate records."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    skip = {"the", "of", "at", "in", "de", "di", "university", "universite", "universidad"}
    return " ".join(w for w in re.findall(r"[a-z]+", plain) if w not in skip)


def same_school(a, b):
    a, b = school_key(a), school_key(b)
    return a == b or SequenceMatcher(None, a, b).ratio() >= 0.9


class QuizData:
    """The approved records, loaded in five queries, with the counts the questions need."""

    def __init__(self):
        self.name, self.page, self.year, self.school_of = {}, {}, {}, {}
        self.nameable = set()
        for pk, first, last, page, year, school_id, private in PhD.objects.filter(validated=True).order_by().values_list(
                "pk", "firstName", "lastName", "URL_for_detail", "year", "school_id", "never_post_to_bluesky"):
            self.name[pk] = " ".join(("%s %s" % (first or "", last or "")).split())
            self.page[pk] = page  # the name used in their page's address
            self.year[pk] = year if year and year >= EARLIEST_YEAR else None
            self.school_of[pk] = school_id
            # people who asked not to be featured are counted, but never named
            if not private:
                self.nameable.add(pk)

        self.advisors, self.students = defaultdict(set), defaultdict(set)
        for student, advisor in PhD.advisor.through.objects.values_list("from_phd_id", "to_phd_id"):
            if student in self.name:
                # includes advisors awaiting approval, so nobody looks like they had fewer than they did
                self.advisors[student].add(advisor)
                if advisor in self.name:
                    self.students[advisor].add(student)

        self.schools = dict(school.objects.exclude(name="Unknown").order_by().values_list("pk", "name"))
        self.specializations = dict(specialization.objects.order_by().values_list("pk", "name"))
        self.specialists = defaultdict(set)
        for person, special in PhD.specialization.through.objects.values_list("phd_id", "specialization_id"):
            if person in self.name:
                self.specialists[special].add(person)

        self.student_counts = {pk: len(kids) for pk, kids in self.students.items()}
        self.school_counts = Counter(s for s in self.school_of.values() if s in self.schools)
        # well-connected people, whom players have a chance of knowing
        self.known = sorted(pk for pk, n in self.student_counts.items()
                            if n >= KNOWN_STUDENTS and pk in self.nameable and self.year[pk])

    def descendants(self, person):
        found, queue = set(), [person]
        while queue:
            for kid in self.students.get(queue.pop(), ()):
                if kid not in found:
                    found.add(kid)
                    queue.append(kid)
        found.discard(person)
        return found

    def generations_from(self, ancestor):
        """Map each descendant to how many generations they are below `ancestor`.

        People who descend by routes of different lengths are left out, because
        they have no single right answer.
        """
        found, level = defaultdict(set), {ancestor}
        for generation in range(1, 21):  # the limit stops a loop in the data running forever
            level = {kid for person in level for kid in self.students.get(person, ())}
            for person in level:
                found[person].add(generation)
        return {person: min(numbers) for person, numbers in found.items() if len(numbers) == 1}


# Helpers

def make_question(rng, text, right, wrong, explanation, note="", person=None, subjects=(), counts=None,
                  number="%d", lowest_first=False):
    """Assemble a question, or return None if there aren't enough distinct options.

    `counts` maps each option to its number, to list the wrong options' numbers
    in the explanation. `number` is how to write them, and they run from the
    highest down unless `lowest_first` is set.
    """
    wrong = [w for w in dict.fromkeys(wrong) if w != right]
    if len(wrong) < OPTIONS - 1:
        return None
    wrong = wrong[:OPTIONS - 1]
    if counts:
        ranked = sorted(sorted(wrong), key=counts.get, reverse=not lowest_first)
        listed = ["%s (%s)" % (w, number % counts[w]) for w in ranked]
        explanation += " The others: %s and %s." % (", ".join(listed[:-1]), listed[-1])
    options = [right, *wrong]
    rng.shuffle(options)
    return {
        "text": text,
        "note": note,
        "options": options,
        "answer": options.index(right),
        "explanation": explanation,
        "person": person,            # whose page to link to once it's answered
        "subjects": list(subjects),  # people who shouldn't come up again this round
    }


def record_holder(rng, values, allowed=None):
    """The outright leader and some runners-up, or None if first place is tied."""
    ranked = sorted(values, key=lambda k: (-values[k], k))
    if len(ranked) < OPTIONS or values[ranked[0]] == values[ranked[1]]:
        return None
    if allowed is not None:
        if ranked[0] not in allowed:
            return None
        ranked = [k for k in ranked if k in allowed]
    runners_up = ranked[1:11]
    rng.shuffle(runners_up)
    return ranked[0], runners_up


def clear_winner(rng, values):
    """A random item and some that rank clearly, but not hopelessly, below it."""
    items = sorted(values)
    rng.shuffle(items)
    for winner in items:
        lower = sorted((k for k in values if values[k] * CLEAR_LEAD < values[winner]),
                       key=lambda k: (-values[k], k))[:15]
        if len(lower) >= OPTIONS - 1:
            rng.shuffle(lower)
            return winner, lower
    return None


def distinct_schools(data, right, others):
    """Drop schools that look like a second record of one already in the question."""
    kept = [right]
    for pk in others:
        if not any(same_school(data.schools[pk], data.schools[k]) for k in kept):
            kept.append(pk)
    return kept[1:]


# Record questions: one fixed answer at any given time

def most_students(data, rng):
    found = record_holder(rng, data.student_counts, data.nameable)
    if not found:
        return None
    top, others = found
    return make_question(
        rng, "Who has advised the most PhD students in our database?",
        data.name[top], [data.name[k] for k in others],
        "%s, with %s." % (data.name[top], plural(data.student_counts[top], "student")),
        person=top, subjects=[top], counts={data.name[k]: data.student_counts[k] for k in others})


def most_descendants(data, rng):
    counts = {pk: len(data.descendants(pk)) for pk in data.students}
    found = record_holder(rng, counts, data.nameable)
    if not found:
        return None
    top, others = found
    return make_question(
        rng, "Who has the most academic descendants in our database?",
        data.name[top], [data.name[k] for k in others],
        "%s, with %s." % (data.name[top], plural(counts[top], "descendant")),
        note="Descendants are a person's PhD students, their students' students, and so on.",
        person=top, subjects=[top], counts={data.name[k]: counts[k] for k in others})


def biggest_school(data, rng):
    found = record_holder(rng, data.school_counts)
    if not found:
        return None
    top, others = found
    return make_question(
        rng, "Which university has awarded the most PhDs in our database?",
        data.schools[top], [data.schools[k] for k in distinct_schools(data, top, others)],
        "%s, with %s." % (data.schools[top], plural(data.school_counts[top], "PhD")),
        counts={data.schools[k]: data.school_counts[k] for k in others})


def biggest_specialization(data, rng):
    counts = {k: len(people) for k, people in data.specialists.items()}
    found = record_holder(rng, counts)
    if not found:
        return None
    top, others = found
    return make_question(
        rng, "Which specialization is listed for the most people in our database?",
        data.specializations[top], [data.specializations[k] for k in others],
        "%s, listed for %d people." % (data.specializations[top], counts[top]),
        counts={data.specializations[k]: counts[k] for k in others})


# Varied questions: different people, places or years each time

def more_students(data, rng):
    found = clear_winner(rng, {pk: data.student_counts[pk] for pk in data.known})
    if not found:
        return None
    top, others = found
    return make_question(
        rng, "Which of these people has advised the most PhD students in our database?",
        data.name[top], [data.name[k] for k in others],
        "%s, with %s." % (data.name[top], plural(data.student_counts[top], "student")),
        person=top, subjects=[top], counts={data.name[k]: data.student_counts[k] for k in others})


def busiest_year(data, rng):
    counts = Counter(year for year in data.year.values() if year)
    found = clear_winner(rng, {year: n for year, n in counts.items() if n >= 10})
    if not found:
        return None
    top, others = found
    return make_question(
        rng, "Which of these years saw the most PhDs awarded, according to our database?",
        str(top), [str(k) for k in others],
        "%d, with %s." % (top, plural(counts[top], "PhD")),
        counts={str(k): counts[k] for k in others})


def average_students(data, rng):
    averages = {k: sum(data.student_counts.get(p, 0) for p in people) / len(people)
                for k, people in data.specialists.items() if len(people) >= MIN_SPECIALISTS}
    found = clear_winner(rng, averages)
    if not found:
        return None
    top, others = found
    return make_question(
        rng, "In which of these specializations have people advised the most PhD students on average?",
        data.specializations[top], [data.specializations[k] for k in others],
        "%s, with an average of %.2f students per person." % (data.specializations[top], averages[top]),
        note="This counts everyone listed with the specialization, including people with no students.",
        counts={data.specializations[k]: averages[k] for k in others}, number="%.2f")


def school_for_specialization(data, rng):
    specials = sorted(data.specialists)
    rng.shuffle(specials)
    for special in specials:
        counts = Counter(data.school_of[p] for p in data.specialists[special] if data.school_of[p] in data.schools)
        ranked = sorted(counts, key=lambda k: (-counts[k], k))
        if len(ranked) < OPTIONS or counts[ranked[0]] < 8:
            continue
        top = ranked[0]
        others = [k for k in ranked[1:12] if counts[k] * CLEAR_LEAD < counts[top]]
        rng.shuffle(others)
        question = make_question(
            rng, "Which of these universities has awarded the most PhDs to people who specialize in %s, "
                 "according to our database?" % data.specializations[special],
            data.schools[top], [data.schools[k] for k in distinct_schools(data, top, others)],
            "%s, with %s." % (data.schools[top], plural(counts[top], "PhD")),
            counts={data.schools[k]: counts[k] for k in others})
        if question:
            return question
    return None


def earlier_advisors(data, year, exclude):
    """Plausible wrong answers for an advisor question: advisors who qualified before `year`."""
    return [pk for pk in data.known if year - 45 <= data.year[pk] < year and pk not in exclude]


def only_advisor(data, person):
    """The person's advisor, if they have exactly one and we can name them."""
    advisors = data.advisors.get(person, ())
    if len(advisors) == 1:
        (advisor,) = advisors
        if advisor in data.nameable and advisor != person:
            return advisor
    return None


def who_advised(data, rng):
    if not data.known:
        return None
    person = rng.choice(data.known)
    advisor = only_advisor(data, person)
    if advisor is None:
        return None
    others = earlier_advisors(data, data.year[person], {person, advisor})
    rng.shuffle(others)
    return make_question(
        rng, "Who was %s's PhD advisor?" % data.name[person],
        data.name[advisor], [data.name[k] for k in others],
        "%s (PhD %d) was advised by %s." % (data.name[person], data.year[person], data.name[advisor]),
        person=person, subjects=[person, advisor])


def grand_advisor(data, rng):
    if not data.known:
        return None
    person = rng.choice(data.known)
    advisor = only_advisor(data, person)
    grand = only_advisor(data, advisor) if advisor else None
    if grand is None or grand == person or not data.year[advisor]:
        return None
    others = earlier_advisors(data, data.year[advisor], {person, advisor, grand})
    rng.shuffle(others)
    return make_question(
        rng, "Who is %s's academic grandparent?" % data.name[person],
        data.name[grand], [data.name[k] for k in others],
        "%s was advised by %s, who was advised by %s." % (data.name[person], data.name[advisor], data.name[grand]),
        note="An academic grandparent is the PhD advisor of someone's PhD advisor.",
        person=person, subjects=[person, advisor, grand])


def whose_student(data, rng):
    if not data.known:
        return None
    advisor = rng.choice(data.known)
    # people with no advisor listed could be this person's students without our knowing
    dated = [pk for pk in sorted(data.nameable) if data.year[pk] and data.advisors.get(pk)]
    mine = [pk for pk in dated if pk in data.students[advisor]]
    if not mine:
        return None
    student = rng.choice(mine)
    others = [pk for pk in dated if abs(data.year[pk] - data.year[student]) <= 10
              and pk not in data.students[advisor] and pk != advisor]
    rng.shuffle(others)
    return make_question(
        rng, "Which of these people was a PhD student of %s?" % data.name[advisor],
        data.name[student], [data.name[k] for k in others],
        "%s advised %s (PhD %d)." % (data.name[advisor], data.name[student], data.year[student]),
        person=student, subjects=[advisor, student])


def which_school(data, rng):
    big = {k for k, n in data.school_counts.items() if n >= MIN_SCHOOL_PHDS}
    people = [pk for pk in data.known if data.school_of[pk] in big]
    if not people:
        return None
    person = rng.choice(people)
    right = data.school_of[person]
    others = sorted(big - {right})
    rng.shuffle(others)
    return make_question(
        rng, "Where did %s earn their PhD?" % data.name[person],
        data.schools[right], [data.schools[k] for k in distinct_schools(data, right, others)],
        "%s earned their PhD at %s in %d." % (data.name[person], data.schools[right], data.year[person]),
        person=person, subjects=[person])


def earliest_phd(data, rng):
    if not data.known:
        return None
    first = rng.choice(data.known)
    others = [pk for pk in data.known if 5 <= data.year[pk] - data.year[first] <= 25]
    rng.shuffle(others)
    return make_question(
        rng, "Which of these people earned their PhD first?",
        data.name[first], [data.name[k] for k in others],
        "%s, in %d." % (data.name[first], data.year[first]),
        person=first, subjects=[first], counts={data.name[k]: data.year[k] for k in others}, lowest_first=True)


# Comes up exactly once in every round

def generations_from_hooton(data, rng):
    hooton = next((pk for pk in data.nameable if data.name[pk] == HOOTON), None)
    if hooton is None:
        return None
    generations = data.generations_from(hooton)
    big_names = sorted(pk for pk in generations
                       if pk in data.nameable and data.student_counts.get(pk, 0) >= BIG_NAME_STUDENTS)
    rng.shuffle(big_names)
    for person in big_names:
        generation = generations[person]
        others = [pk for pk in big_names if generations[pk] != generation]
        # one line of descent, from Hooton to this person, to show with the answer
        line = [person]
        while line[0] != hooton:
            above = generations[line[0]] - 1
            line.insert(0, hooton if above == 0 else min(
                pk for pk in data.advisors[line[0]] if generations.get(pk) == above))
        if len(others) < OPTIONS - 1 or not data.nameable.issuperset(line):
            continue
        return make_question(
            rng, "Which of these people is %s removed from %s?" % (plural(generation, "academic generation"), HOOTON),
            data.name[person], [data.name[k] for k in others],
            "The line runs %s." % " → ".join(data.name[pk] for pk in line),
            note="Hooton's own PhD students are one generation removed, their students are two, and so on.",
            person=person, subjects=line[1:])
    return None


RECORD_QUESTIONS = [most_students, most_descendants, biggest_school, biggest_specialization]
VARIED_QUESTIONS = [more_students, busiest_year, average_students, school_for_specialization, who_advised,
                    grand_advisor, whose_student, which_school, earliest_phd]


def record_kinds(questions):
    """Which record questions a round contained."""
    names = {question_type.__name__ for question_type in RECORD_QUESTIONS}
    return {question["kind"] for question in questions} & names


def build_round(rng=None, avoid=()):
    """Return ROUND_LENGTH questions in random order, or None if the data is too thin.

    `avoid` names record questions to leave out, because the player just had them.
    """
    rng = rng or random.SystemRandom()
    data = QuizData()
    questions, texts, subjects = [], set(), set()

    def add(question_type, attempts):
        for _ in range(attempts):
            question = question_type(data, rng)
            if question and question["text"] not in texts and subjects.isdisjoint(question["subjects"]):
                question["kind"] = question_type.__name__
                question["person_name"] = data.name.get(question["person"], "")
                question["person_page"] = data.page.get(question["person"])
                texts.add(question["text"])
                subjects.update(question["subjects"])
                questions.append(question)
                return

    add(generations_from_hooton, 1)
    # Just one record question, as regular players soon learn their answers. If the
    # first choice is tied for first place, try the others.
    for question_type in rng.sample(RECORD_QUESTIONS, len(RECORD_QUESTIONS)):
        if question_type.__name__ not in avoid and not record_kinds(questions):
            add(question_type, 1)
    varied = list(VARIED_QUESTIONS)
    if most_students.__name__ in record_kinds(questions):
        varied.remove(more_students)  # it would feel like the same question twice
    # go round the varied types until the round is full, for up to three questions of each
    for _ in range(3):
        for question_type in rng.sample(varied, len(varied)):
            if len(questions) == ROUND_LENGTH:
                break
            add(question_type, 10)

    if len(questions) < ROUND_LENGTH:
        return None
    rng.shuffle(questions)
    # chosen now, so the message stays the same on a reload and on the results page
    for question, message in zip(questions, rng.sample(WRONG_MESSAGES, len(WRONG_MESSAGES))):
        question["wrong_message"] = message
    return questions
