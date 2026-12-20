"""Offline synthetic marker detector conversion and Frigate CPU inference."""

import hashlib
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

import numpy as np


def dataset() -> tuple[np.ndarray, np.ndarray, list[dict[str, object]]]:
    """Generate distinct sequences with distractors and empty frames."""
    rng = np.random.default_rng(107)
    images = []
    targets = []
    manifest = []
    for sequence in range(48):
        frame = rng.integers(0, 40, (32, 32, 3), dtype=np.uint8)
        location = sequence % 16
        y, x = divmod(location, 4)
        present = sequence % 3 != 0
        intensity = 150 if sequence % 2 else 240
        frame[y * 8 : y * 8 + 8, x * 8 : x * 8 + 8] = (
            [intensity, 15, 15] if present else [intensity] * 3
        )
        target = np.zeros(16)
        if present:
            target[location] = 1
        images.append(frame)
        targets.append(target)
        manifest.append(
            dict(
                sequence=sequence,
                split="train"
                if sequence < 24
                else "validation"
                if sequence < 36
                else "test",
                light=intensity,
                present=present,
                cell=location,
                sha256=hashlib.sha256(frame.tobytes()).hexdigest(),
            )
        )
    return np.stack(images), np.stack(targets), manifest


def convert(weights: np.ndarray) -> bytes:
    """Export the fitted cell classifier with the four SSD output tensors."""
    import flatbuffers
    import tensorflow as tf
    from tensorflow.lite.python import schema_py_generated as schema

    boxes = tf.constant(
        [[y / 4, x / 4, (y + 1) / 4, (x + 1) / 4] for y in range(4) for x in range(4)],
        tf.float32,
    )
    coefficients = tf.constant(weights.astype(np.float32))

    @tf.function(input_signature=[tf.TensorSpec([1, 32, 32, 3], tf.uint8)])
    def detect(image):
        color = tf.nn.avg_pool2d(tf.cast(image, tf.float32) / 255, 8, 8, "VALID")
        score = (
            tf.reduce_sum(tf.reshape(color, [16, 3]) * coefficients[:3], axis=1)
            + coefficients[3]
        )
        best = tf.argmax(score, output_type=tf.int32)
        return (
            tf.reshape(tf.gather(boxes, best), [1, 1, 4]),
            tf.zeros([1, 1]),
            tf.reshape(tf.clip_by_value(tf.reduce_max(score), 0.0, 1.0), [1, 1]),
            tf.ones([1]),
        )

    concrete = detect.get_concrete_function()
    raw = tf.lite.TFLiteConverter.from_concrete_functions([concrete]).convert()
    # Conversion may reorder outputs. Bind by the concrete signature names.
    model = schema.ModelT.InitFromObj(schema.Model.GetRootAsModel(raw, 0))
    graph = model.subgraphs[0]
    by_name = {graph.tensors[i].name.decode(): i for i in graph.outputs}
    graph.outputs = [by_name[t.name.split(":")[0]] for t in concrete.outputs]
    builder = flatbuffers.Builder(4096)
    builder.Finish(model.Pack(builder), file_identifier=b"TFL3")
    return bytes(builder.Output())


class TestMarkerDetector(TestCase):
    def test_cpu(self) -> None:
        """Train only on early sequences and run the real CPU adapter on held-out frames."""
        import tensorflow as tf

        from frigate.detectors.detector_utils import ModelTypeEnum, TFLiteDetectionModel

        frames, labels, manifest = dataset()
        features = (
            frames.reshape(48, 4, 8, 4, 8, 3).mean(axis=(2, 4)).reshape(48, 16, 3) / 255
        )
        design = np.concatenate([features, np.ones((48, 16, 1))], axis=2)
        weights = np.linalg.lstsq(
            design[:24].reshape(-1, 4), labels[:24].ravel(), rcond=None
        )[0]
        self.assertTrue(np.array_equal(design[24:36] @ weights >= 0.4, labels[24:36]))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model = root / "marker.tflite"
            model.write_bytes(convert(weights))
            self.assertLess(model.stat().st_size, 1048576)
            (root / "manifest.json").write_text(
                json.dumps(
                    dict(
                        license="synthetic-only",
                        version=1,
                        examples=manifest,
                        weights=weights.tolist(),
                        artifact=hashlib.sha256(model.read_bytes()).hexdigest(),
                    )
                )
            )
            runtime = TFLiteDetectionModel(
                tf.lite.Interpreter(model_path=str(model), num_threads=1),
                SimpleNamespace(model_type=ModelTypeEnum.ssd, width=32, height=32),
                "cpu",
            )
            timings = []
            for i in range(36, 48):
                start = time.perf_counter()
                output = runtime.detect_raw(frames[i : i + 1])
                timings.append((time.perf_counter() - start) * 1000)
                self.assertEqual(output.shape, (20, 6))
                self.assertEqual(int((output[:, 1] >= 0.4).sum()), int(labels[i].sum()))
                if labels[i].any():
                    y, x = divmod(int(labels[i].argmax()), 4)
                    np.testing.assert_allclose(
                        output[0, 2:], [y / 4, x / 4, (y + 1) / 4, (x + 1) / 4]
                    )
            print(
                "Synthetic marker bytes and ms",
                model.stat().st_size,
                np.percentile(timings, [50, 95, 99]),
            )
