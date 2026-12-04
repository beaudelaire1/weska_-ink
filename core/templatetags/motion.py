"""Filters for text animations (static/css/motion.css)."""
from django import template

register = template.Library()


@register.filter
def letter_words(text):
    """Split ``text`` into words of ``(index, letter)`` pairs, the index counting letters across words.

    The template wraps each letter in its own element and staggers the animation with the index,
    while each word stays in one element so that a line never breaks inside it.
    """
    index = 0
    words = []
    for word in text.split():
        letters = []
        for letter in word:
            letters.append((index, letter))
            index += 1
        words.append(letters)
    return words
