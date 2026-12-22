import pytest

def test_s15_exact_policies_and_redis_shape():
    from backend.services.memory_reset_policy import POLICIES, redis_action, RELATIONSHIP_FIELDS
    assert len(POLICIES)==160
    assert POLICIES['chat_voice_cleanup']['action']=='delete'
    assert POLICIES['chat_voice_alert']['action']=='preserve'
    assert POLICIES['chat_voice_usage']['action']=='preserve'
    assert POLICIES['chat_voice_admin_grant']['action']=='preserve'
    assert POLICIES['chat_voice_admin_audit']['action']=='preserve'
    assert POLICIES['chat_group_attempt']['action']=='delete'
    assert POLICIES['chat_send_intent']['action']=='delete'
    assert POLICIES['chat_voice_draft']['action']=='delete'
    assert POLICIES['chat_voice_listening']['action']=='delete'
    assert POLICIES['chat_voice_message']['action']=='delete'
    assert set(RELATIONSHIP_FIELDS)=={'relation_description','user_description','character_purpose','character_attitude','future_timestamp','future_action'}
    assert POLICIES['users']['action']=='preserve'
    assert POLICIES['ai_diary']['action']=='preserve'
    assert POLICIES['voice_usage_ledger']['action']=='preserve'
    assert redis_action('emb:v2:'+'a'*64+':text-embedding-v4:1024:l2-v1:'+'b'*64)=='delete'
    for key in ['emb:v2:bad','embedding_stats:total','voice.calls','voice:followup:count:abc','agent:count:1:2026-10-10','active_config:persona']:
        assert redis_action(key)=='preserve'
    assert redis_action('emb:'+'a'*32)=='delete'
    assert redis_action('voice:session_context:test-call')=='delete'
