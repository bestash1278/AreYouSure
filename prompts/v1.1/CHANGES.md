# prompts/v1.1 — v1 대비 변경점

v1은 보존한다. v1.1은 평가 중 근거 범위 오류로 문항 평가가 반복 실패한 사례(기록서 7.40)를 줄이기 위한 수정본이다.

- `common_system.txt` 규칙 5: 근거는 판정에 필요한 핵심 줄만, 한 근거는 end_line - start_line ≤ 40(최대 41줄), start_line ≤ end_line, code_excerpt 20줄 이하, 조각 전체를 근거로 내지 않음, 지킬 수 없으면 근거를 내지 않음을 명시.
- `answer_evaluation.txt`, `project_analysis.txt`: 근거를 쓰는 항목에 같은 제한을 한 줄 추가.
- `follow_up_question.txt`, `question_generation.txt`, `final_evaluation.txt`: 출력에 Evidence가 없어 내용은 같고 version만 v1.1.
- 앱 기본 버전(config.py·.env.example의 PROMPT_VERSION)을 v1.1로 변경. v1과 v1.1은 10단계에서 같은 입력으로 비교한다.
