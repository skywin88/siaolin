import { GetServerSideProps } from 'next'

export const getServerSideProps: GetServerSideProps = async () => {
    return {
        redirect: {
            destination: '/profile',
            permanent: true,
        },
    }
}

export default function TaiKhoanRedirect() {
    return null
}
