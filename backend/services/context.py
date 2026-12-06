"""What the model sees: a summary of old turns plus the newest history that fits the budget."""

Message = dict[str, str]

SUMMARY_NOTE = 'Краткое содержание предыдущей части диалога:\n'


def build_context(
    history: list[Message], question: str, budget: int, summary: str | None = None
) -> list[Message]:
    """Summary (if any), the newest history that fits the budget, then the question."""
    room = budget - len(question)
    kept: list[Message] = []
    for message in reversed(history):
        room -= len(message['content'])
        if room < 0:
            break
        kept.append(message)
    kept.reverse()
    while kept and kept[0]['role'] == 'assistant':
        del kept[0]
    head = [{'role': 'system', 'content': SUMMARY_NOTE + summary}] if summary else []
    return [*head, *kept, {'role': 'user', 'content': question}]


def turns_to_fold(sizes: list[int], question_size: int, budget: int) -> int:
    """How many of the oldest turns go into the summary now; 0 when everything fits.

    The latest turn stays verbatim whenever it fits next to the question; older turns stay
    while the kept text is within half the budget. At most one budget of text is folded per
    call, so a long chat that was never summarized catches up over several messages.
    """
    if sum(sizes) + question_size <= budget:
        return 0
    room = budget - question_size
    kept = 0
    foldable = len(sizes)
    while foldable:
        kept += sizes[foldable - 1]
        if kept > room or (foldable < len(sizes) and kept > budget // 2):
            break
        foldable -= 1
    count = chunk = 0
    while count < foldable and (count == 0 or chunk + sizes[count] <= budget):
        chunk += sizes[count]
        count += 1
    return count


SUMMARY_INSTRUCTION = (
    'Ты ведёшь конспект диалога пользователя с ассистентом. Обнови конспект с учётом новых '
    'реплик. Сохрани факты о пользователе и его задаче, вводные, ограничения, принятые решения '
    'и открытые вопросы. Пиши кратко, по пунктам, на языке диалога, не длиннее {limit} символов. '
    'Верни только текст конспекта.'
)


def summary_request(
    summary: str | None, turns: list[tuple[str, str]], budget: int
) -> list[Message]:
    """The request that folds `turns` (question, answer) into the running summary."""
    clip = budget // 2
    parts = [f'Прежний конспект:\n{summary or "нет"}', 'Новые реплики:']
    for question, answer in turns:
        parts += [f'Пользователь: {question[:clip]}', f'Ассистент: {answer[:clip]}']
    return [
        {'role': 'system', 'content': SUMMARY_INSTRUCTION.format(limit=budget // 4)},
        {'role': 'user', 'content': '\n\n'.join(parts)},
    ]
