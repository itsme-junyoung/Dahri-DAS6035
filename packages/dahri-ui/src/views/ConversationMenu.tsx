import { useEffect, useRef } from "react";
import { Check, MessageCircle } from "lucide-react";
import type { Conversation } from "../lib/conversation";
import type { Care } from "./MacCare";

interface Props {
  session: Conversation;
  care: Care;
  onClose: () => void;
}

export function ConversationMenu({ session, care, onClose }: Props) {
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const opener = document.activeElement;
    function outside(event: PointerEvent) {
      if (container.current && !(event.target as Element).closest(".talk-menu, [data-menu]")) onClose();
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape" && container.current) {
        onClose();
        if (opener instanceof HTMLElement) opener.focus();
      }
    }
    container.current?.querySelector("button")?.focus();
    window.addEventListener("keydown", escape);
    window.addEventListener("pointerdown", outside);
    return () => {
      window.removeEventListener("keydown", escape);
      window.removeEventListener("pointerdown", outside);
    };
  }, [onClose]);

  return (
    <div className="talk-menu chats" ref={container}>
      <h2>이번에 나눈 대화</h2>
      {care.board && (
        <button
          type="button"
          onClick={() => {
            session.open("chat:home");
            onClose();
          }}
        >
          <MessageCircle />
          <span>
            다리와 나눈 이야기
            <small>대화와 날짜별 정리 기록</small>
          </span>
        </button>
      )}
      {!session.threads.length && <p>아직 나눈 대화가 없어요.</p>}
      {session.threads
        .filter((t) => !care.board || t.id !== "chat:home")
        .map((thread) => (
          <button
            key={thread.id}
            type="button"
            onClick={() => {
              session.open(thread.id);
              onClose();
            }}
          >
            <MessageCircle />
            <span>
              {thread.title}
              <small>
                {thread.draft
                  ? "작성 중 · " + thread.draft
                  : thread.messages.at(-1)?.text}
              </small>
            </span>
            {thread.id === session.active?.id && <Check />}
          </button>
        ))}
      <hr />
      <p>앱을 종료하면 대화와 작성 중인 내용이 사라져요.</p>
    </div>
  );
}
