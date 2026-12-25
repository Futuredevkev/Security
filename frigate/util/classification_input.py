"""Shared image preprocessing for training, inference and offline review."""

import cv2
import numpy as np

CLASSIFICATION_INPUT_SIZE = (224, 224)


def resize_classification_image(image: np.ndarray) -> np.ndarray:
    """Use the same OpenCV interpolation for all classification inputs."""
    return cv2.resize(image, CLASSIFICATION_INPUT_SIZE)
