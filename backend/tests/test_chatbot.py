def test_chatbot_uses_gemini_for_authenticated_question(client, auth_headers_student, monkeypatch):
    from app.routers import chatbot

    def fake_gemini(message, role, context):
        assert message == "How do I book an appointment?"
        assert role == "student"
        assert "appointments" in context
        return "Choose a lecturer, select an available slot, enter your purpose and submit."

    monkeypatch.setattr(chatbot, "generate_gemini_answer", fake_gemini)
    res = client.post(
        "/api/chat/message",
        headers=auth_headers_student,
        json={"message": "How do I book an appointment?"},
    )
    assert res.status_code == 200
    assert "select an available slot" in res.json()["answer"]
    assert res.json()["suggestions"] == []


def test_chatbot_answers_question_using_gemini(client, auth_headers_student, monkeypatch):
    from app.routers import chatbot

    monkeypatch.setattr(
        chatbot,
        "generate_gemini_answer",
        lambda message, role, context: "The appointment is pending lecturer approval.",
    )
    res = client.post(
        "/api/chat/message",
        headers=auth_headers_student,
        json={"message": "What is happening with my booking?"},
    )
    assert res.status_code == 200
    assert res.json()["answer"] == "The appointment is pending lecturer approval."


def test_chatbot_rejects_unauthenticated_requests(client):
    res = client.post("/api/chat/message", json={"message": "How do I book?"})
    assert res.status_code == 401


def test_chatbot_validates_empty_messages(client, auth_headers_student):
    res = client.post(
        "/api/chat/message",
        headers=auth_headers_student,
        json={"message": ""},
    )
    assert res.status_code == 422


def test_chatbot_validates_message_length(client, auth_headers_student):
    res = client.post(
        "/api/chat/message",
        headers=auth_headers_student,
        json={"message": "x" * 1001},
    )
    assert res.status_code == 422
