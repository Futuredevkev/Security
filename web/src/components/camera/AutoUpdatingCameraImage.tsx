import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import CameraImage from "./CameraImage";

type AutoUpdatingCameraImageProps = {
  camera: string;
  searchParams?: URLSearchParams;
  showFps?: boolean;
  className?: string;
  cameraClasses?: string;
  reloadInterval?: number;
  periodicCache?: boolean;
};

const MIN_LOAD_TIMEOUT_MS = 200;
const ERROR_RETRY_MS = 1000;

export default function AutoUpdatingCameraImage({
  camera,
  searchParams = undefined,
  showFps = true,
  className,
  cameraClasses,
  reloadInterval = MIN_LOAD_TIMEOUT_MS,
  periodicCache = false,
}: AutoUpdatingCameraImageProps) {
  const [key, setKey] = useState(Date.now());
  const [fps, setFps] = useState<string>("0");
  const previousInterval = useRef(reloadInterval);
  const timeoutRef = useRef<NodeJS.Timeout | null>(null);

  useEffect(() => {
    // The initial key already requests a frame. Refresh only on a change.
    const changed = previousInterval.current !== reloadInterval;
    previousInterval.current = reloadInterval;
    if (reloadInterval == -1) {
      return;
    }

    if (changed) {
      // Visibility can settle just after mount. Keep the fresh request
      // and schedule its successor if it finished while polling was paused.
      const age = Date.now() - key;
      if (age >= 0 && age < MIN_LOAD_TIMEOUT_MS) {
        timeoutRef.current = setTimeout(
          () => setKey(Date.now()),
          Math.max(1, reloadInterval - age),
        );
      } else {
        setKey(Date.now());
      }
    }

    return () => {
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
    };
  }, [key, reloadInterval]);

  const handleLoad = useCallback(() => {
    setIsCached(true);

    if (reloadInterval == -1) {
      return;
    }

    if (timeoutRef.current) {
      clearTimeout(timeoutRef.current);
    }

    const loadTime = Date.now() - key;

    if (showFps) {
      setFps((1000 / Math.max(loadTime, reloadInterval)).toFixed(1));
    }

    timeoutRef.current = setTimeout(
      () => {
        setKey(Date.now());
      },
      loadTime > reloadInterval ? 1 : reloadInterval,
    );
  }, [key, reloadInterval, showFps]);

  const handleError = useCallback(() => {
    if (reloadInterval == -1) {
      return;
    }

    // the periodic cache url doesn't change between retries, so drop it
    setIsCached(true);

    if (timeoutRef.current) {
      clearTimeout(timeoutRef.current);
    }

    timeoutRef.current = setTimeout(
      () => setKey(Date.now()),
      Math.max(reloadInterval, ERROR_RETRY_MS),
    );
  }, [reloadInterval]);

  // periodic cache to reduce loading indicator

  const [isCached, setIsCached] = useState(false);

  const cacheKey = useMemo(() => {
    let baseParam: string;

    if (periodicCache && !isCached) {
      const date = new Date(key);
      date.setMinutes(date.getMinutes() - (date.getMinutes() % 10), 0, 0);

      baseParam = `store=1&cache=${date.getTime() / 1000}`;
    } else {
      baseParam = `cache=${key}`;
    }

    return `${baseParam}${searchParams ? `&${searchParams}` : ""}`;
  }, [isCached, periodicCache, key, searchParams]);

  return (
    <div className={className}>
      <CameraImage
        camera={camera}
        onload={handleLoad}
        onerror={handleError}
        searchParams={cacheKey}
        className={cameraClasses}
      />
      {showFps ? <span className="text-xs">Displaying at {fps}fps</span> : null}
    </div>
  );
}
