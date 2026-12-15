import httpx
import pytest

from academic_bot.verifier import EmailVerificationResult, classify_smtp_reply, lookup_mx_records, verify_email


def test_classify_smtp_reply_distinguishes_policy_block_from_unknown_user():
    assert classify_smtp_reply(250, "2.1.5 Recipient OK") == "accepted"
    assert classify_smtp_reply(550, "5.7.1 Service unavailable, Client host blocked using Spamhaus") == "policy_blocked"
    assert classify_smtp_reply(550, "5.1.1 The email account that you tried to reach does not exist") == "rejected"


@pytest.mark.anyio
async def test_verify_email_blank_and_bad_syntax():
    res_blank = await verify_email("")
    assert res_blank.status == "unlisted"

    res_bad = await verify_email("not-an-email")
    assert res_bad.status == "invalid_syntax"
    assert res_bad.syntax_valid is False


@pytest.mark.anyio
async def test_verify_email_valid_and_invalid_mx_via_mock_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.params.get("name", "")
        if name == "mit.edu":
            return httpx.Response(
                200,
                json={"Status": 0, "Answer": [{"type": 15, "data": "10 mx.mit.edu."}]},
            )
        return httpx.Response(200, json={"Status": 3, "Answer": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ok = await verify_email("wesg@mit.edu", client=client, known_source_url="https://arxiv.org/html/2401.12181")
        assert ok.status == "verified_public_and_mx"
        assert ok.mx_valid is True
        assert ok.is_academic is True
        assert ok.mx_hosts == ["mx.mit.edu"]

        unconf = await verify_email("random999@mit.edu", client=client)
        assert unconf.status == "unconfirmed_mailbox"
        assert unconf.mx_valid is True

        bad_dom = await verify_email("alice@nonexistent-uni-xyz.edu", client=client)
        assert bad_dom.status == "invalid_domain"
        assert bad_dom.mx_valid is False
