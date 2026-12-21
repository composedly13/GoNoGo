"""Human-readable results with scope and denominator disclosure."""


def _percent(value):
    return "해당 없음" if value is None else f"{value*100:.2f}%"


def render_report(result):
    lines = ["# PC 모델 학습·평가 결과", "",
             "**가상 데이터에 대한 PC 실험 결과입니다. 실제 스마트홈 정확도나 Nordic 성능이 아닙니다.**", "",
             f"검증용 데이터로 선택한 모델: **{result['selected_model']}**.",
             "신경망과 로지스틱 회귀의 가중치는 train으로 학습하고, checkpoint·문턱값·모델 선택은 validation만 사용했습니다.",
             "test는 모든 설정을 고정한 뒤 평가했습니다. null 라벨은 학습·평가에서 제외했고 예측 CSV에는 보존했습니다.", "",
             "## 사용한 데이터", "", "| 구분 | 전체 기록 | 사용한 정답 | 제외한 null | 전체 group | 유효 group |",
             "|---|---:|---:|---:|---:|---:|"]
    for split, row in result["splits"].items():
        lines.append(f"| {split} | {row['total']} | {row['known']} | {row['excluded_unknown']} | {row['groups']} | {row['known_groups']} |")
    lines += ["", "## 고정 시험 결과", "",
              "| 방법 | 정확도 | 반복 재현율 | 정상 오탐률 | 균형 정확도 | 오탐 건수 | 놓친 반복 |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for name, method in result["methods"].items():
        metrics = method["test"]
        confusion = metrics["confusion"]
        lines.append(f"| {name} | {_percent(metrics['accuracy'])} | {_percent(metrics['recall'])} | "
                     f"{_percent(metrics['fpr'])} | {_percent(metrics['balanced_accuracy'])} | "
                     f"{confusion['fp']} | {confusion['fn']} |")
    lines += ["", "- 정상 오탐률 = 실제 라벨 0 중 1로 예측한 비율. 반복 재현율 = 실제 라벨 1 중 찾아낸 비율.",
              "- 균형 정확도 = 반복 재현율과 정상 정답률의 평균. 다수인 정상 사례만 맞추는 효과를 구분합니다.",
              "- train_prior는 학습 데이터의 반복 비율을 항상 출력하는 기준선입니다. rule은 과거의 빠른 X/Y/X 변화를 찾는 규칙입니다.",
              "- 창별 지표이며 같은 세션의 겹치는 기록이 포함됩니다. 독립 실험 횟수나 신뢰구간으로 해석하지 않습니다.", "",
              "## 학습 설정", "", "| 모델 | 가중치·편향 수 | 선택 epoch / 실행 epoch | 검증 문턱값 | 검증 균형 정확도 |",
              "|---|---:|---:|---:|---:|"]
    for name in ("logistic", "mlp"):
        row = result["methods"][name]
        training = row["training"]
        lines.append(f"| {name} | {row['parameter_count']} | {training['best_epoch']} / {training['epochs_run']} | "
                     f"{row['threshold']:.2f} | {_percent(row['validation']['balanced_accuracy'])} |")
    lines += ["", "입력은 실험용 특징 18개이며, 신경망은 18→8 ReLU→1 sigmoid입니다.",
              "정규화 평균·표준편차는 정답이 있는 train 기록에서만 구했습니다. 상수 특징의 scale은 1입니다.",
              "Adam(lr=0.01), L2=0.0001, batch=128, 최대 200 epoch(이번 실행 상한은 metrics.json 참조), patience=30입니다.",
              "선택 문턱값은 validation 균형 정확도 최대, 동률이면 낮은 오탐률→0.5에 가까운 값→큰 문턱값 순입니다.",
              "두 학습 모델 선택은 validation 균형 정확도→낮은 오탐률→적은 가중치 수 순입니다.", "",
              "## 결과를 해석할 때", "",
              "반복의 정의는 데이터셋의 임시 미래 관측 라벨입니다. 모델은 Go/No-Go/Hold 행동이나 A 정지를 결정하지 않습니다.",
              "p_repeat는 모델의 보정되지 않은 추정치입니다. 별도 confidence는 아직 계산하지 않으며 정확한 확률로 보장하지 않습니다.",
              "똑같은 과거에도 반복/안정 두 미래가 있는 대응 사례가 있어 과거만으로 모든 정답을 확정할 수 없습니다.",
              "생성 패턴의 고정된 분포·종료 방식에 대한 편향이 있습니다. 실제 세션으로 학습·평가·보정한 결과가 필요합니다.",
              "높은 합성 점수가 실제 환경 일반화, No-Go 지연 충족, NPU 가속이나 절전 이점을 증명하지 않습니다.",
              "18개 특징은 ADR의 68개 입력과 호환되지 않습니다. 보드 업로드·양자화·NPU 변환·실제 센서 수집은 하지 않았습니다.", "",
              "## 파일", "",
              "- model_logistic.json / model_mlp.json: 가중치, 전처리, 문턱값, 라벨 정의, 출처 해시.",
              "- metrics.json: 전체 수치와 상황별 test 진단. 상황 이름은 모델 입력에 사용하지 않았습니다.",
              "- test_predictions.csv: null 포함 각 시험 기록의 고정 예측.",
              "- learning_curves.csv: epoch별 train/validation BCE.",
              "- feature_spec.json: 실험용 18개 특징의 순서·스케일.",
              "- manifest.json: 입력 데이터·구현·출력 파일 해시와 실행 환경.", ""]
    return "\n".join(lines)
