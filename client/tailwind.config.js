module.exports = {
    content: ["./pages/**/*.{js,ts,jsx,tsx}", "./components/**/*.{js,ts,jsx,tsx}"],
    darkMode: 'media',
    theme: {
        extend: {
            width: {
                '96': '24rem'
            },
            colors: {
                'bg-page': 'var(--bg-page)',
                'bg-base': 'var(--bg-base)',
                'bg-surface': 'var(--bg-surface)',
                'bg-elevated': 'var(--bg-elevated)',
                'border-subtle': 'var(--border-subtle)',
                'accent-brand': 'var(--accent)',
                'fpt-bg': 'var(--bg-base)',
                'fpt-secondary': 'var(--bg-surface)',
                'fpt-card': 'var(--bg-surface)',
                'fpt-elevated': 'var(--bg-elevated)',
                'fpt-glass': 'rgba(25, 27, 36, 0.85)',
                'fpt-orange': 'var(--accent)',
                'fpt-orange-hover': '#FF7315',
                'fpt-red': '#E50914',
                'fpt-footer': '#0A0B0F',
                magenta: {
                    400: '#FF4D94',
                    500: '#FF006E',
                    600: '#D9005B',
                },
            },
            fontFamily: {
                sans: ['"Be Vietnam Pro"', '"Plus Jakarta Sans"', '-apple-system', 'BlinkMacSystemFont', 'sans-serif'],
                serif: ['"Playfair Display"', '"Be Vietnam Pro"', 'Georgia', 'serif'],
                outfit: ['"Be Vietnam Pro"', '"Plus Jakarta Sans"', 'sans-serif'],
                jakarta: ['"Plus Jakarta Sans"', '"Be Vietnam Pro"', 'sans-serif'],
            },
            transitionTimingFunction: {
                'ease-lucian': 'cubic-bezier(0.22, 1, 0.36, 1)',
            },
        },
        spinner: (theme) => ({
            default: {
                color: '#dae1e7',
                size: '1em',
                border: '2px',
                speed: '500ms',
            },
        }),
    },
    variants: {
        extend: {},
    },
    plugins: [],
};
