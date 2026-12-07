"""Studio routing vocabulary stays deterministic and explicit."""
from history_core.marker_review import route_requests


NEW_STUDIO_SKILLS = {
    'character-body-optimization': '请使用 character-body-optimization 调整角色形体比例',
    'face-detail-refinement': '请使用面部精修处理脸部细节',
    'blender-material-lookdev': '请用 blender 材质 lookdev 校准材质球',
    'figurine-pose-qa': '请做手办姿势 QA 验收',
    'ai-3d-figure-refinement': '请用 AI 3D 手办精修优化人物',
    'shot-replication': '请按参考镜头复刻这段运镜',
    'studio-client-package': '请整理客户交付包',
    'cao-swarm': '请用 cao swarm 调度 worker',
    'zcode-director': '请让 zcode 导演独立审阅',
    'student-3d-report-pdf': '请生成学生 3D 报告 PDF',
    'apple-keynote-3d-video': '请制作 keynote 3D 视频',
}


def test_new_studio_rules_route_named_or_described_requests():
    for skill, text in NEW_STUDIO_SKILLS.items():
        hits = [name for name, _ in route_requests(text, 'studio')]
        assert skill in hits, (skill, hits)


def test_retired_default_rules_stay_available_and_new_rules_are_not_all_preset():
    assert [name for name, _ in route_requests('请使用 blender-mesh-xray 检查改模', 'studio')] == ['blender-mesh-xray']
    assert [name for name, _ in route_requests('请使用 tracemesh-recall 检索对话', 'studio')] == []
    assert 'tracemesh-recall' in [name for name, _ in route_requests('请使用 tracemesh-recall 检索对话', 'all')]
