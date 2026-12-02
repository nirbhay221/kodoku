---
name: read-a-dossier
description: How to read a Kodoku dossier and judge how far one of its rules can be trusted. Use when asked what a dead project did, or whether a rule is right.
---

# Read a dossier

1. `list_runs` for the newest run, then `get_dossier` for the organ. Look at `status` and `open_items` first: folders
   listed as missed were not read, so a rule that is not there may still exist in the code.
2. `search_items` for the subject, then `get_item` for each hit. Quote the cited file and lines.
3. Weigh it. `high` means code and a test are cited, `medium` code only, `low` documents only. The quote proves the lines
   exist. It does not prove that the sentence about them is right.
4. Search `open_questions` for the same subject. A question there means nothing has settled the point yet.
5. Say what is unknown. Never fill a gap from general knowledge of the project.
