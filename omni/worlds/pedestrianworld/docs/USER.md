# The user simulator (the walker)

**Plain version.** The user is a tourist who only does what the agent says: walks to the next corner, tells the agent where it is,
and waits. Like a patient friend who never guesses.

- Corner to corner is the one street mode. The user walks to the next corner or the destination door, stops there alone, and says
 where it is ("Okay, I'm at <corner>. Where should I go next?", fixed wording, never paraphrased). Free metres exist only in an open
 area; this map has none.
- The user names the nearest corner, so reading a street sign is not a skill under test.
- "Go straight" is never a turn. "Turn around, then turn left" is both turns. "Cross, then turn right" turns at the far kerb.
- An agent turn never stops or delays the walk. The user stops at a corner, at the destination, or when told "stop", "stop here",
 "stop now", "please stop", "stand still", "stay here", "wait here" or "wait there". "Hold on, let me check" never stops it.
- Standing, the check-in is always "Which way should I go?". The walking ask ("Am I still going the right way?") is not
 used: it would change how often the agent is spoken to. No pushed notices to the agent (`--nav-push` stays off).
- Lines of the user's model are filtered: the agent's own words said back are dropped, the tool's words about a refused move are
 taken out. The fixed lines (corner, arrival, thanks) are never filtered.
- A cue `when: corner` is always true while the user stands at a kerb; use `when: crossing` or `with: <cue id>` for a mix.
- Arrival is scripted: within 5 m of the door on its side the user stops and says "I'm at <place>, thank you!".
