"""Messages written for the person who caused them, readable in their language (UX-4).

The backend doesn't know the reader's language. A raise whose message carries
values passes its English sentence as a template and the values apart:
`str(exc)` stays the English (logs, tests), and the frontend looks the template
up in its translation table. A message with no values needs none of this: its
text is its template.
"""


def user_error[E: Exception](exc_type: type[E], template: str, **values) -> E:
    exc = exc_type(template.format(**values))
    exc.template = template
    exc.values = values
    return exc
