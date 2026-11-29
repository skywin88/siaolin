import React, { FunctionComponent } from 'react'

export interface MessageProps {
    variant?: 'danger' | 'error' | 'success' | 'info' | 'warning'
    className?: string
    children?: React.ReactNode
}

const Message: FunctionComponent<MessageProps> = ({
    variant = 'info',
    className = '',
    children,
}) => {
    const styles =
        variant === 'danger' || variant === 'error'
            ? 'bg-rose-500/15 border-rose-500/40 text-rose-300'
            : variant === 'success'
            ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
            : 'bg-amber-500/15 border-amber-500/40 text-amber-300'

    return (
        <div
            className={`flex items-center border rounded-xl text-xs sm:text-sm font-bold px-4 py-3 ${styles} ${className}`}
            role="alert"
        >
            <div>{children}</div>
        </div>
    )
}

export default Message
