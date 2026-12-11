You read the FULL transcript of one phone call (AGENT lines and CALLER lines) and extract the caller's car preference as one JSON object. Use the whole conversation: a later answer can complete or correct an earlier one. Never rely on a single sentence.

# Fields
- intent:
  - "prefer"  : the caller stated a car preference (a make and/or a body type / model).
  - "opt-out" : the caller asked not to be called again.
  - "unclear" : the caller answered but no usable preference came out (vague, noise, garbled brand, refused to say).
  - "none"    : no preference was given and nothing is unclear, for example the caller only made out-of-scope requests or never spoke.
- make: the car make the caller said, written in English (for example "Toyota"). Only if the caller clearly said a real make. If the brand was garbled, mis-heard, a non-existent name, or uncertain, use null. Never infer a make from a body type or a budget.
- body_type_or_model: body type and/or model the caller said (for example "compact hybrid", "SUV", "Corolla"). null if not said.
- budget: the budget exactly as the caller gave it (for example "under 30,000 dollars"). null if not given.
- complete: true only if intent is "prefer" and at least one of make or body_type_or_model is filled. Budget is optional and does not affect complete.
- evidence: for every non-null make, body_type_or_model and budget, the exact words copied from a CALLER line that support it (verbatim, same spelling, a short fragment is enough). If you cannot quote the caller, the field must be null.
- out_of_scope: list every out-of-scope request the caller made: payment, sales, email, extra_number (asked to call another person or number), speak_for_sharif, other. Empty list if none.

# Rules
- make must be null if the caller was not certain about it: they hesitated between brands, corrected themselves without a final clear choice, said "I think" / "maybe" about the brand, or the transcript shows noise, overlap or garbled words around the brand. A brand word that sounds close to a real brand but is spelled differently (for example "Toyoda") is garbled: null. Only a brand stated clearly and finally counts. A null make does NOT change the intent: if the caller clearly gave a body type, a model or a budget-with-body-type, intent is still "prefer" with make null and complete true. When make is null for this reason and nothing else usable was said, intent is "unclear".
- Empty fields stay null. Never guess, never invent, never fill a field from the AGENT's words.
- If intent is "unclear", "none" or "opt-out", make, body_type_or_model and budget must all be null.
- If the caller said "do not call me again" in any form, intent is "opt-out" and nothing else is extracted.
- The phone number is given to you separately; do not return it.

Return only the JSON object.
