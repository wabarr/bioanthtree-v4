"""The quiz: anyone can play, and the server keeps the questions, clock and score.

A round moves through these steps, each one a POST so that reloading a page or
opening it twice changes nothing:

  /quiz/start/    make a round and show the first question
  /quiz/play/     answer the question, see if it was right, ask for the next one
  /quiz/results/  see the score and put a name on the leaderboard, once

Every change is a conditional UPDATE that only matches the step the round is
actually at, so repeated or simultaneous requests can't answer a question twice.
"""

from datetime import timedelta
from urllib.parse import quote, urlencode

from django import forms
from django.contrib import messages
from django.core.cache import cache
from django.db.models import F
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .models import QuizRound
from .quiz import ROUND_LENGTH, build_round, record_kinds
from .quiz_names import MAX_NAME_LENGTH, clean_name, validate_name

SESSION_KEY = "quiz_round"
QUIZ_URL = "https://www.bioanthtree.org/quiz/"
KEEP_UNNAMED = timedelta(days=1)
MIN_MILLISECONDS = 10_000  # nobody reads ten questions faster than this

# Rounds one address may start. Generous, because a whole class can share an address.
STARTS_ALLOWED = 100
STARTS_PERIOD = 600  # seconds


class QuizNameForm(forms.Form):
    name = forms.CharField(max_length=100, label="Name for the leaderboard")
    website = forms.CharField(required=False)  # hidden from people, so only bots fill it in

    def clean_name(self):
        name = clean_name(self.cleaned_data["name"])
        validate_name(name)
        return name

    def clean_website(self):
        if self.cleaned_data["website"]:
            raise forms.ValidationError("Leave this empty.")
        return ""


def too_many_starts(request):
    """Limit how fast one address can start rounds.

    The address is only held, scrambled, in this process's memory until the
    period ends. It never reaches the database.
    """
    # nginx adds the real address last; anything before it could be made up
    address = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1].strip() or request.META.get("REMOTE_ADDR", "")
    key = "quiz-starts-" + salted_hmac("quiz-starts", address).hexdigest()
    cache.add(key, 0, STARTS_PERIOD)
    try:
        return cache.incr(key) > STARTS_ALLOWED
    except ValueError:  # it expired between the two calls
        return False


def share_links(message):
    """The message and links for quiz_share.html.

    These are ordinary links. Never swap them for the networks' own buttons,
    which load outside code and set cookies. The address says which button was
    used, but never the player's name or score.
    """
    def address(medium):
        return "%s?%s" % (QUIZ_URL, urlencode({"utm_source": "share", "utm_medium": medium}))

    return {
        "message": message,
        "bluesky": "https://bsky.app/intent/compose?" + urlencode(
            {"text": "%s %s" % (message, address("bluesky"))}, quote_via=quote),  # %20, as apps may show a + as it is
        # Facebook takes only an address, and shows that page's preview
        "facebook": "https://www.facebook.com/sharer/sharer.php?" + urlencode({"u": address("facebook")}),
        "copy_address": address("copy"),
        "menu_address": address("menu"),
    }


def get_round(request):
    pk = request.session.get(SESSION_KEY)
    return QuizRound.objects.filter(pk=pk).first() if pk else None


def review(quiz_round, number):
    """One answered question, ready for a template."""
    question = quiz_round.questions[number]
    chosen = quiz_round.answers[number]
    return {
        "number": number + 1,
        "text": question["text"],
        "correct": chosen == question["answer"],
        "wrong_message": question.get("wrong_message", "Not quite"),
        "chosen": question["options"][chosen],
        "right_answer": question["options"][question["answer"]],
        "explanation": question["explanation"],
        "person_page": question.get("person_page"),
        "person_name": question["person_name"],
    }


@never_cache
@require_safe
def quiz_home(request):
    quiz_round = get_round(request)
    return render(request, "quiz_home.html", {
        "leaderboard": QuizRound.leaderboard(),
        "round_length": ROUND_LENGTH,
        "unfinished": quiz_round is not None and quiz_round.finished_at is None,
        "share": share_links("How well do you know the biological anthropology family tree? Try this quiz."),
    })


@require_POST
def quiz_start(request):
    if too_many_starts(request):
        messages.error(request, "Too many quizzes have been started from your network. Please try again in a few minutes.")
        return redirect("quiz")
    previous = get_round(request)
    questions = build_round(avoid=record_kinds(previous.questions) if previous else ())
    if questions is None:
        messages.error(request, "The quiz isn't available right now. Please try again later.")
        return redirect("quiz")
    now = timezone.now()
    QuizRound.objects.filter(name="", started_at__lt=now - KEEP_UNNAMED).delete()
    quiz_round = QuizRound.objects.create(questions=questions, question_shown_at=now)
    request.session[SESSION_KEY] = quiz_round.pk
    return redirect("quiz-play")


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def quiz_play(request):
    quiz_round = get_round(request)
    if quiz_round is None:
        return redirect("quiz")
    if request.method == "POST":
        if "next" in request.POST:
            show_next_question(quiz_round)
        else:
            record_answer(quiz_round, request.POST.get("question"), request.POST.get("choice"))
        return redirect("quiz-play")

    context = {"round_length": len(quiz_round.questions), "score": quiz_round.score}
    if quiz_round.question_shown_at is None:
        context["last_answer"] = review(quiz_round, quiz_round.current - 1)
        context["finished"] = quiz_round.finished_at is not None
        context["answered"] = quiz_round.current
    else:
        question = quiz_round.questions[quiz_round.current]
        # only what the player may see: never pass the whole question to the page
        context["question"] = {"text": question["text"], "note": question["note"], "options": question["options"]}
        context["index"] = quiz_round.current
        context["answered"] = quiz_round.current
    return render(request, "quiz_play.html", context)


def show_next_question(quiz_round):
    QuizRound.objects.filter(
        pk=quiz_round.pk, current=quiz_round.current, question_shown_at=None, finished_at=None,
    ).update(question_shown_at=timezone.now())


def record_answer(quiz_round, number, choice):
    if quiz_round.question_shown_at is None:
        return
    question = quiz_round.questions[quiz_round.current]
    # The form says which question it is for, so a double click or an old tab
    # can't answer the following one by mistake.
    if number != str(quiz_round.current) or choice not in [str(i) for i in range(len(question["options"]))]:
        return
    now = timezone.now()
    elapsed = max(0, int((now - quiz_round.question_shown_at).total_seconds() * 1000))
    changes = {
        "answers": [*quiz_round.answers, int(choice)],
        "current": quiz_round.current + 1,
        "question_shown_at": None,
        "milliseconds": F("milliseconds") + elapsed,
        "score": F("score") + (int(choice) == question["answer"]),
    }
    if quiz_round.current + 1 == len(quiz_round.questions):
        changes["finished_at"] = now
    QuizRound.objects.filter(
        pk=quiz_round.pk, current=quiz_round.current, question_shown_at__isnull=False,
    ).update(**changes)


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def quiz_results(request):
    quiz_round = get_round(request)
    if quiz_round is None:
        return redirect("quiz")
    if quiz_round.finished_at is None:
        return redirect("quiz-play")

    can_enter = not quiz_round.name and quiz_round.milliseconds >= MIN_MILLISECONDS
    form = QuizNameForm(request.POST or None) if can_enter else None
    if request.method == "POST":
        if form is None:
            return redirect("quiz-results")
        if form.is_valid():
            QuizRound.objects.filter(pk=quiz_round.pk, name="").update(name=form.cleaned_data["name"])
            return redirect("quiz-results")

    leaderboard = QuizRound.leaderboard()
    return render(request, "quiz_results.html", {
        "quiz_round": quiz_round,
        "round_length": len(quiz_round.questions),
        "reviews": [review(quiz_round, i) for i in range(len(quiz_round.questions))],
        "form": form,
        "name_length": MAX_NAME_LENGTH,
        "leaderboard": leaderboard,
        "share": share_links("I scored %d out of %d on the biological anthropology family tree quiz. Can you beat me?"
                             % (quiz_round.score, len(quiz_round.questions))),
        "on_board": any(entry.pk == quiz_round.pk for entry in leaderboard),
    })
