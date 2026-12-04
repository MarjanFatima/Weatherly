"""MLflow wrapper so a registered model can be loaded anywhere with mlflow.pyfunc.load_model().

Input: rows from the feature builder (e.g. data/features/live_<date>.csv).
Output: p_fog (calibrated probability of dense fog) and alert (p_fog >= the model's threshold).
"""
from __future__ import annotations

import mlflow.pyfunc
import pandas as pd


class FogPyfunc(mlflow.pyfunc.PythonModel):
    def load_context(self, context):
        import joblib
        self.model = joblib.load(context.artifacts["fog_model"])

    def predict(self, context, model_input: pd.DataFrame, params=None) -> pd.DataFrame:
        out = self.model.predict(model_input)
        out["threshold"] = self.model.threshold
        out["model"] = self.model.name
        return out
