"""단계 판정 모델(rf_ens) 클래스. 저장된 모델(rf_ens.joblib)을 불러올 때 필요합니다."""
import numpy as np
from sklearn.ensemble import RandomForestClassifier


class AveragedForests:
    """특징 묶음별로 RF를 따로 학습하고 단계 확률을 평균합니다."""

    def __init__(self, column_groups):
        self.column_groups = column_groups

    def fit(self, features, phases):
        self.models = [RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42)
                       .fit(features[cols], phases) for cols in self.column_groups]
        self.classes_ = self.models[0].classes_
        return self

    def predict_proba(self, features):
        return np.mean([m.predict_proba(features[cols]) for m, cols in zip(self.models, self.column_groups)], axis=0)
