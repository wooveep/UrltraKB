"""The single lightweight CPU profile. Names alone never identify model weights."""

PROFILE_ID = "rapidocr-3.4.0-ppocrv4-cpu-v1"
ENGINE_VERSION = "3.4.0"
RUNTIME_VERSION = "1.23.2"
MODELS = {
    "ch_PP-OCRv4_det_infer.onnx": (
        "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9"
    ),
    "ch_ppocr_mobile_v2.0_cls_infer.onnx": (
        "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c"
    ),
    "ch_PP-OCRv4_rec_infer.onnx": (
        "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b"
    ),
    "ppocr_keys_v1.txt": "28b2362ad4ab2dc38769aa72feb535e3a9ddb3fd2a7585a05920e6393b1dc7f7",
}
FONT_DIGEST = "e2bc8a2e7f37474b774fff8db758681ece40bb6947a90d571bce9dd60671a8e4"


def engine_parameters(models, font):
    return {
        "Det.model_path": str(models / "ch_PP-OCRv4_det_infer.onnx"),
        "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_infer.onnx"),
        "Rec.model_path": str(models / "ch_PP-OCRv4_rec_infer.onnx"),
        "Rec.rec_keys_path": str(models / "ppocr_keys_v1.txt"),
        "Global.font_path": str(font),
        "Global.log_level": "warning",
        "EngineConfig.onnxruntime.intra_op_num_threads": 1,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "EngineConfig.onnxruntime.use_cuda": False,
        "EngineConfig.onnxruntime.use_dml": False,
        "EngineConfig.onnxruntime.use_cann": False,
    }
