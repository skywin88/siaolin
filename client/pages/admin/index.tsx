import { GetServerSideProps } from 'next'

export const getServerSideProps: GetServerSideProps = async () => {
  return {
    redirect: {
      destination: '/',
      permanent: false,
    },
  }
}

export const AdminDecoyPage: React.FC = () => {
  return null
}

export default AdminDecoyPage
