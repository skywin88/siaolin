import React, { FunctionComponent } from 'react'
import { FaStar, FaStarHalfAlt, FaRegStar } from 'react-icons/fa'

interface RatingProps {
    value: number
    color?: string
}

const Rating: FunctionComponent<RatingProps> = ({
    value,
    color = '#f8e825',
}) => {
    const numValue = Number(value) || 0
    const normalized = numValue > 5 ? numValue / 2 : numValue

    return (
        <div className="rating flex items-center space-x-0.5">
            {[...Array(5)].map((_, i) => {
                const full = normalized >= i + 1
                const half = !full && normalized >= i + 0.5

                return (
                    <span key={`star-${i}`}>
                        {full ? (
                            <FaStar color={color} size={18} />
                        ) : half ? (
                            <FaStarHalfAlt color={color} size={18} />
                        ) : (
                            <FaRegStar color={color} size={18} />
                        )}
                    </span>
                )
            })}
        </div>
    )
}

export default Rating
