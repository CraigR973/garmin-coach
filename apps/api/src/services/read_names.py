"""Somebody else's name in what the coach wrote, put right before he sees it (Decision #540).

The nightly review found a stored ride read that called him by another person's name. Nothing
the read was given held it and the repair step had not touched it: the model made it up. The
steps between the model and the stored read looked for the app's own words and for dates in
figures, never for a name.

The four reads after exercise, the morning brief and the weekly and monthly reviews
(Decision #541) call this last, just before they are stored. The chat does not.

A name becomes his own only when all three hold, because a wrong correction is worse than a
missed one:

* it is a common first name in ``FIRST_NAMES``, which leaves out every name that is also an
  ordinary word, a place, or something a coach might write;
* nothing the read was given holds it, neither the prompt nor the information sent with it. A
  friend he mentions in a check-in, or a name in a workout's title, is left alone;
* it stands on its own. A full name, a saint, a storm or a saying is about something else.

Putting his name in its place reads right wherever the wrong one stood ("— Deborah: eat as
normal", "Deborah's usual range"). Taking the name out would need a rule for each place.

A name that is not in the list still gets through, to the nightly review.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

#: Common first names in Britain and beyond. Left out on purpose, since a read might use the
#: word itself: a colour he sees every day (Amber), months (April, May, June), VO2 Max, moves
#: and tests (Arnold, Bruce, Scott, Thomas, Alexander, Douglas), tools (Allen), food and drink
#: (Olive, Ginger, Jasmine, Basil, Victoria, Stella, Angus), Scottish places (Ben, Glen, Iona,
#: Isla, Lewis, Arran) and everyday words (Will, Mark, Grace, Rose, Jack, Frank, Miles, Joy).
#: Craig is left out because he is real, and runs the app.
FIRST_NAMES: Final[frozenset[str]] = frozenset(
    """
    Aaron Abigail Adam Adrian Agnes Ahmed Aidan Aimee Aisha Alan Alasdair Alastair Albert Alec
    Alex Alexandra Alfred Alice Alison Alistair Allan Amanda Amelia Amy Andrea Andrew Andy
    Angela Anita Ann Anna Anne Annette Annie Anthony Antonio Antony Archie Astrid Audrey Barbara
    Barry Beatrice Becky Benjamin Bernadette Bernard Beth Bethany Betty Beverley Bobby Bradley
    Brandon Brenda Brendan Brian Bridget Bryan Callum Calum Cameron Carl Carla Carlos Caroline
    Carolyn Catherine Cathy Charles Charlie Charlotte Cheryl Chloe Chris Christina Christine
    Christopher Claire Clara Clare Clive Colin Colleen Connor Conor Curtis Damian Damien Dan
    Daniel Danielle Danny Darren Dave David Davie Debbie Deborah Debra Denise Dennis Derek Diana
    Diane Diego Dominic Donald Donna Doreen Doris Dorothy Dougie Duncan Dylan Eddie Edgar Edith
    Edward Edwin Eileen Elaine Eleanor Elena Elizabeth Ella Ellen Ellie Elliot Elsie Emily Emma
    Eric Erik Erin Ernest Esther Ethan Ethel Euan Eva Evan Evelyn Ewan Fatima Felix Fergus
    Finlay Fiona Frances Francesca Francis Fraser Fred Frederick Gareth Garry Gary Gavin Gemma
    Geoff Geoffrey George Gerald Geraldine Gerard Gerry Gilbert Gillian Gloria Gordon Graeme
    Graham Greg Gregory Hamish Hannah Harold Harriet Harry Harvey Hassan Hayley Hector Helen
    Henry Herbert Hilary Howard Hugh Hugo Iain Ian Imogen Ingrid Irene Isaac Isabel Isabella
    Isabelle Ivan Ivor Jacob Jacqueline Jake James Jamie Jane Janet Janice Jason Jean Jeff
    Jeffrey Jennifer Jenny Jeremy Jerry Jesse Jessica Jill Jim Jimmy Jo Joan Joanna Joanne Jodie
    Joe Joel John Johnny Jon Jonathan Jose Joseph Josephine Joshua Joyce Juan Judith Judy Julia
    Julian Julie Justin Karen Karl Kate Katherine Kathleen Kathryn Katie Kayleigh Keith Kelly
    Ken Kenneth Kenny Kevin Kieran Kim Kimberley Kirsten Kirsty Kyle Lachlan Larry Laura Lauren
    Laurence Lawrence Leanne Lee Len Leo Leon Leonard Lesley Leslie Liam Linda Lindsay Lisa Liz
    Lorna Louis Louisa Louise Luca Lucas Lucy Luis Luke Lydia Lynn Lynne Maggie Malcolm Mandy
    Marc Marco Marcus Margaret Maria Marian Marie Marilyn Marion Marjorie Martha Martin Martyn
    Mary Matt Matthew Maureen Maurice Maya Megan Melanie Melissa Mia Michael Michelle Miguel
    Mike Miranda Mohammed Moira Molly Monica Morag Muhammad Muriel Murray Nancy Naomi Natalie
    Natasha Nathan Neil Niall Nicholas Nicola Nicole Nigel Nina Noah Nora Oliver Olivia Oscar
    Owen Pablo Pamela Patricia Patrick Paul Paula Pauline Pedro Penelope Percy Pete Peter Phil
    Philip Philippa Phillip Phoebe Phyllis Pierre Polly Priya Rachael Rachel Raj Ralph Raymond
    Rebecca Reginald Rhona Richard Rick Rita Robbie Robert Roberta Roderick Rodney Roland Ron
    Ronald Ronnie Rory Rosie Ross Roy Rupert Russell Ruth Ryan Sally Sam Samantha Samuel Sandra
    Sanjay Sara Sarah Sean Sebastian Shane Sharon Shaun Sheena Sheila Shirley Shona Sian Simon
    Sofia Sonia Sophia Sophie Stacey Stanley Stephanie Stephen Steve Steven Stewart Stuart Susan
    Susannah Suzanne Sven Sylvia Tamara Tanya Tara Ted Terence Teresa Terry Theresa Tim Timothy
    Tina Toby Tom Tommy Tony Tracey Tracy Trevor Ursula Valerie Vanessa Vera Veronica Vicky
    Vincent Vivien Walter Warren Wayne Wendy William Willie Yvonne Zachary Zara Zoe
    """.split()
)

#: A capitalised word on its own; an underscore round it is italics, not part of the word.
_NAME: Final = re.compile(r"(?<![^\W_])(?<!-)[A-Z][a-z]+(?![^\W_]|-)")
_WORD: Final = re.compile(r"[^\W\d_]+")
#: An escape in text sent as JSON. "\n" straight before a name would hide it: "\nAlan".
_ESCAPE: Final = re.compile(r"\\(?:[bfnrt]|u[0-9a-fA-F]{4})")
#: The word just before, when it makes the name part of something else: a title, a saint, a
#: storm, a place, or a saying ("steady Eddie", "robbing Peter to pay Paul").
_PART_OF_MORE: Final = frozenset(
    "st saint king queen prince princess sir lord lady dr mr mrs ms storm lake mount port fort "
    "average even every steady rob robbing pay".split()
)
_WORD_BEFORE: Final = re.compile(r"([^\W\d_]+)\.? \Z")
#: A capitalised word straight after it: a full name, or a street.
_SURNAME: Final = re.compile(r" [A-Z][a-z]")


def put_right_names(markdown: str, *, his_name: str, given: Iterable[str]) -> tuple[str, list[str]]:
    """``markdown`` with each first name that is not his, and that he never gave, made his.

    ``given`` is every text the model was sent. Returns the text and the names replaced, in
    the order they stood. Without a name of his to put in, the text is returned as it is.
    """

    own = his_name.split()[0] if his_name.strip() else ""
    others = {name for name in _NAME.findall(markdown) if name in FIRST_NAMES}
    others = {name for name in others if name.casefold() != own.casefold()}
    if others:
        others -= _names_given(given)
    if not own or not others:
        return markdown, []
    replaced: list[str] = []

    def _his(match: re.Match[str]) -> str:
        name = match.group(0)
        if name not in others or _part_of_more(markdown, match):
            return name
        replaced.append(name)
        return own

    return _NAME.sub(_his, markdown), replaced


def _names_given(given: Iterable[str]) -> set[str]:
    """The names in what the read was given, whatever case he wrote them in."""

    words = {word.casefold() for text in given for word in _WORD.findall(_ESCAPE.sub(" ", text))}
    return {name for name in FIRST_NAMES if name.casefold() in words}


def _part_of_more(markdown: str, match: re.Match[str]) -> bool:
    before = _WORD_BEFORE.search(markdown, max(0, match.start() - 20), match.start())
    word = before.group(1) if before else ""
    return (
        word.casefold() in _PART_OF_MORE
        or word in FIRST_NAMES
        or _SURNAME.match(markdown, match.end()) is not None
    )
