"""Current local time and date, formatted to be read aloud."""

from datetime import datetime

SCHEMA = {
    "name": "get_time_and_date",
    "description": (
        "Get the current local date and time. Use whenever the user asks what "
        "time or what day it is, or when a request depends on today's date."
    ),
    "input_schema": {"type": "object", "properties": {}},
}


def run() -> str:
    now = datetime.now()
    # %#I is the Windows form of %-I: hour without a leading zero. Returning
    # "4:05 PM" rather than "16:05" keeps the synthesizer from saying
    # "sixteen oh five".
    return now.strftime("%A, %B %d, %Y at %#I:%M %p")
