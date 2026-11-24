import React from "react";

export interface SkeletonProps extends React.HTMLAttributes<HTMLDivElement> {
  lines?: number;
}

export const Skeleton: React.FC<SkeletonProps> = ({ className = "", ...rest }) => (
  <div
    aria-hidden="true"
    className={`ukb-motion-pulse rounded-lg bg-[var(--bg-elevated)] ${className}`}
    {...rest}
  />
);

export const SkeletonBlock: React.FC<{ lines?: number; className?: string }> = ({
  lines = 3,
  className = "",
}) => (
  <div className={`space-y-2.5 ${className}`} aria-busy="true" aria-label="加载中">
    {Array.from({ length: lines }).map((_, idx) => (
      <Skeleton
        key={idx}
        className={`h-3.5 ${idx === 0 ? "w-2/3" : idx === lines - 1 ? "w-1/2" : "w-full"}`}
      />
    ))}
  </div>
);
