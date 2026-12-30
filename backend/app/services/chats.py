"""공고 대화방에서 주고받은 말(#178). app의 guest 작업공간 전용. 질문과 답을 한 쌍으로 저장한다.

지운 대화방은 목록에서 빼려고 표시를 남긴다(#192). DB는 글이 빈 행 하나, 메모리는 빈 목록이다.
질문과 답은 비어 있지 않게 저장하므로 겹치지 않는다. 다시 대화하면 표시가 남아 있어도 지운 방이 아니다.
"""
from psycopg import errors

from backend.app.db import SessionGone

MAX_SHOWN = 100  # 대화방을 다시 열 때 보여 주는 최근 메시지 수


class Chats:
    def __init__(self, pool, memory=None):
        self.pool = pool
        self.memory = memory  # {(세션, 공고): [메시지]}. 초기화는 MemoryProfiles.forget이 한다

    def add(self, session, posting_id, question, answer):
        """메모리 저장소는 session_guard 안에서 부른다."""
        if not self.pool:
            self.memory.setdefault((session, posting_id), []).extend(
                [{"role": "user", "content": question}, {"role": "assistant", "content": answer}])
            return
        try:
            with self.pool.connection() as conn:
                # PostgreSQL text는 NUL 문자를 받지 않는다. 그것만 있던 글은 빈칸으로 남겨 조회 형식을 지킨다
                conn.execute("insert into posting_chats (session_id, posting_id, role, content) "
                             "values (%s, %s, 'user', %s), (%s, %s, 'assistant', %s)",
                             (session, posting_id, question.replace("\0", "") or " ",
                              session, posting_id, answer.replace("\0", "") or " "))
        except errors.ForeignKeyViolation:
            raise SessionGone("답을 만드는 사이 세션이 초기화됐어요.") from None

    def list(self, session, posting_id):
        if not self.pool:
            return self.memory.get((session, posting_id), [])[-MAX_SHOWN:]
        with self.pool.connection() as conn:
            rows = conn.execute("select role, content from posting_chats where session_id = %s and posting_id = %s "
                                "and content <> '' order by id desc limit %s", (session, posting_id, MAX_SHOWN)).fetchall()
        return rows[::-1]

    def delete(self, session, posting_id):
        """그 공고에서 주고받은 말만 지우고 지운 방으로 표시한다. 공고와 판단은 남는다. 메모리 저장소는 session_guard 안에서 부른다."""
        if not self.pool:
            self.memory[session, posting_id] = []
            return
        try:
            with self.pool.connection() as conn, conn.transaction():
                conn.execute("delete from posting_chats where session_id = %s and posting_id = %s", (session, posting_id))
                conn.execute("insert into posting_chats (session_id, posting_id, role, content) "
                             "values (%s, %s, 'assistant', '')", (session, posting_id))
        except errors.ForeignKeyViolation:
            raise SessionGone("대화를 지우는 사이 세션이 초기화됐어요.") from None

    def deleted(self, session):
        """대화를 지운 뒤 다시 대화하지 않은 공고 ID."""
        if not self.pool:
            return [room for (owner, room), messages in self.memory.items() if owner == session and not messages]
        with self.pool.connection() as conn:
            rows = conn.execute("select posting_id from posting_chats where session_id = %s "
                                "group by posting_id having max(content) = '' order by posting_id", (session,)).fetchall()
        return [row["posting_id"] for row in rows]
