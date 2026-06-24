from typing import List
from pad import Msg, _msg_text, token_len


class FlowiseContextAgent():
    """
    A simple context agent for Flowise that mimics the behavior of context management
    by limiting the number of messages and selecting specific message roles.
    This agent does NOT perform any compression or summarization.
    It simply filters and limits messages based on roles and token count.
    """

    def __init__(
        self,
        allow_roles=("user", "assistant", "system"),
        max_messages: int = 320,
        max_tokens: int = 4096,
    ):
        """
        Initialize the FlowiseContextAgent.
        :param allow_roles: Tuple of allowed roles to be included in the context.
        :param max_messages: Maximum number of messages to include in context.
        :param max_tokens: Maximum token budget to be passed to the LLM.
        """
        self.allow_roles = set(allow_roles)
        self.max_messages = max_messages
        self.max_tokens = max_tokens
    
    def compress(self, messages: List[Msg], budget_tokens: int = None):
        if budget_tokens is not None:
            try:
                self.max_tokens = int(budget_tokens)
            except Exception:
                pass
        return self.handle(messages=messages)


    def handle(self, messages: List[Msg]) -> List[Msg]:
        """
        Handle the context for Flowise by:
        - Filtering messages based on roles
        - Limiting the total number of messages
        - Ensuring the total token count doesn't exceed the budget
        :param messages: List of messages to be handled.
        :return: A filtered and truncated list of messages.
        """
        # Step 1: Filter messages by allowed roles (user, assistant, system, etc.)
        filtered_messages = [msg for msg in messages if msg.role in self.allow_roles]

        # Step 2: Check if the token count fits within the budget
        total_tokens = self._count_tokens(filtered_messages)
        if total_tokens <= self.max_tokens:
            # If it's within budget, we just limit the number of messages
            return self._limit_messages(filtered_messages)

        # Step 3: If it's over budget, we need to reduce the number of messages
        return self._reduce_messages_to_fit_budget(filtered_messages)

    def _count_tokens(self, messages: List[Msg]) -> int:
        """Count the total number of tokens for a list of messages."""
        return sum(token_len(_msg_text(m)) for m in messages)

    def _limit_messages(self, messages: List[Msg]) -> List[Msg]:
        """Limit the number of messages to the max_messages."""
        if len(messages) <= self.max_messages:
            return messages
        keep_start = self.max_messages // 2
        keep_end = self.max_messages - keep_start
        return messages[:keep_start] + messages[-keep_end:]

    def _reduce_messages_to_fit_budget(self, messages: List[Msg]) -> List[Msg]:
        """
        Reduce the number of messages to fit within the token budget.
        This method will remove older messages until the total token count is within budget.
        """
        total_tokens = self._count_tokens(messages)

        while total_tokens > self.max_tokens:
            # Remove messages from the middle of the list to reduce token count
            keep_start = len(messages) // 4
            keep_end = len(messages) - keep_start
            messages = messages[:keep_start] + messages[-keep_end:]
            total_tokens = self._count_tokens(messages)

        return messages
