"""XGBoost: Random Forest와 같은 13개 특성·60초·50%/2구간 전환·회차별 평가.

python ai/7_train_phases_xgboost_xyz.py "데이터 폴더" --evaluation both
추가 설치: python -m pip install xgboost
공통 전처리·평가는 같은 폴더의 6_train_phases_random_forest_xyz.py를 사용합니다.
"""

from importlib import import_module

import pandas as pd
from sklearn.preprocessing import LabelEncoder
from sklearn.utils.class_weight import compute_sample_weight


training = import_module("6_train_phases_random_forest_xyz")
MODEL_NAME = "xgboost_xyz"
MODEL_PARAMS = dict(
    n_estimators=200,
    max_depth=3,
    learning_rate=0.1,
    objective="multi:softprob",
    num_class=len(training.PHASES),
    eval_metric="mlogloss",
    tree_method="hist",
    random_state=42,
    n_jobs=1,
)


def require_xgboost():
    try:
        import xgboost
    except ModuleNotFoundError as error:
        if error.name != "xgboost":
            raise
        raise SystemExit("XGBoost가 설치되지 않았습니다. 현재 Python 환경에서 python -m pip install xgboost 를 실행하세요.") from error
    return xgboost


class PhaseProbabilities:
    """XGBoost의 숫자 클래스 확률을 공통 평가기의 단계 이름에 연결합니다."""

    def __init__(self, estimator, classes):
        self.estimator = estimator
        self.classes_ = classes

    def predict_proba(self, features):
        return self.estimator.predict_proba(features)


def fit_model(recordings):
    xgboost = require_xgboost()
    train = pd.concat(list(recordings.values())).dropna(subset=["phase"])
    encoder = LabelEncoder()
    target = encoder.fit_transform(train["phase"])
    model = xgboost.XGBClassifier(**MODEL_PARAMS)
    # RF의 class_weight='balanced'와 같은 빈도 역수 가중치. 평가 데이터는 사용하지 않습니다.
    weights = compute_sample_weight(class_weight="balanced", y=target)
    model.fit(train[training.FEATURES], target, sample_weight=weights)
    return PhaseProbabilities(model, encoder.classes_)


def main():
    xgboost = require_xgboost()
    training.main(
        model_name=MODEL_NAME,
        model_label="XGBoost",
        fit_model_fn=fit_model,
        model_settings={**MODEL_PARAMS, "class_weight": "balanced_sample_weight", "xgboost_version": xgboost.__version__},
    )


if __name__ == "__main__":
    main()
