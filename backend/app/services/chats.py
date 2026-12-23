"""공고 대화방에서 주고받은 말(#178). app의 guest 작업공간 전용. 질문과 답을 한 쌍으로 저장한다."""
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
                                "order by id desc limit %s", (session, posting_id, MAX_SHOWN)).fetchall()
        return rows[::-1]

    def delete(self, session, posting_id):
        """그 공고에서 주고받은 말만 지운다. 공고와 판단은 남는다. 메모리 저장소는 session_guard 안에서 부른다."""
        if not self.pool:
            self.memory.pop((session, posting_id), None)
            return
        with self.pool.connection() as conn:
            conn.execute("delete from posting_chats where session_id = %s and posting_id = %s", (session, posting_id))
